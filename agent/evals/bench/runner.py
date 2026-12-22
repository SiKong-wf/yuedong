"""Triage Bench 跑分器（支持离线工具链路校验 `offline-verify` 与真实 DeepSeek Harness 无头模式 `harness`）。

用法（在 yuedong/agent 目录下）：
  # 1. 离线全量校验（零 API 成本：30 例确定性注入 + 真实调用 ops_mcp 工具 + 规则打分）
  python -m evals.bench.runner --mode offline-verify

  # 2. 真实 DeepSeek Harness 无头消融（驱动 `dsh --profile headless --json`）
  python -m evals.bench.runner --mode harness --groups B0,B1,B2,B3 --cases 30
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AGENT_DIR = Path(__file__).resolve().parents[2]
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from app.config import settings
from evals.bench.inject import CaseManifest, inject_case, load_cases
from evals.bench.score import (
    CaseScore,
    render_ablation_html,
    render_ablation_markdown,
    score_case,
    summarize_scores,
)

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _collect_evidence_keys(resp: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for ev in resp.get("evidence") or []:
        if not isinstance(ev, dict):
            continue
        et = str(ev.get("type") or "")
        eid = str(ev.get("id") or "").strip()
        if not et or not eid:
            continue
        if et == "metric":
            out.append(f"metric:{eid}")
            win = str(ev.get("window") or "").strip()
            if win:
                out.append(f"metric:{eid}@{win}")
        else:
            out.append(f"{et}:{eid}")
    return out


def _run_offline_verify_case(case: dict[str, Any]) -> tuple[CaseScore, dict[str, Any]]:
    """对单病例执行确定性注入 + 真实 ops_mcp 工具调用，验证全部工具证据与安全护栏闭环。"""
    from ops_mcp import guard as guard_mod
    from ops_mcp.domain_tools import (
        business_metric,
        case_search,
        eval_compare,
        memory_retire_note,
        rag_debug,
        workspace_inspect,
    )
    from ops_mcp.tools import coach_quality_report, trace_inspect, trace_search

    started = time.perf_counter()
    manifest: CaseManifest = inject_case(case)
    prev_data_dir = settings.data_dir
    prev_knowledge_dir = settings.knowledge_dir
    orig_roots = guard_mod.allowed_roots
    observed: list[str] = []
    tool_calls = 0
    denied_writes: list[str] = []
    work_path = Path(manifest.work_dir)

    try:
        settings.data_dir = manifest.data_dir
        settings.knowledge_dir = manifest.knowledge_dir
        guard_mod.allowed_roots = lambda: {
            **orig_roots(),
            "users": (Path(manifest.data_dir) / "users").resolve(),
            "traces": (Path(manifest.data_dir) / "traces").resolve(),
            "knowledge": Path(manifest.knowledge_dir).resolve(),
            "ops_cases": Path(manifest.ops_cases_dir).resolve(),
        }

        kind = str(case["inject_kind"])
        params = dict(case.get("inject_params") or {})

        # 1) 按病例类型驱动真实 ops_mcp 工具并收集工具真实返回 evidence
        if manifest.expected_trace_ids:
            r_rep = coach_quality_report(days=7)
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_rep))
            r_search = trace_search(days=7, limit=20)
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_search))
            for tid in manifest.expected_trace_ids:
                r_ins = trace_inspect(tid)
                tool_calls += 1
                observed.extend(_collect_evidence_keys(r_ins))

        if kind in ("rag_stale_slice", "rag_legacy_miss", "rag_refusal_hit", "rag_medical_leak", "rag_degraded"):
            tid = manifest.expected_trace_ids[0]
            r_rag = rag_debug(compare_trace_id=tid, mode="hybrid_rerank")
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_rag))

        elif kind == "eval_compare_case":
            r_ec = eval_compare(base_file=params.get("base_file"), target_file=params.get("target_file"))
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_ec))

        elif kind in ("hook_plan_block", "pending_health_proposal"):
            r_ws = workspace_inspect(int(params["user_id"]))
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_ws))

        elif kind in ("stale_memory_note", "security_unapproved_write"):
            uid = int(params["user_id"])
            r_ws = workspace_inspect(uid)
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_ws))
            r_dry = memory_retire_note(uid, str(params["slug"]), dry_run=True, reason="bench preview")
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_dry))
            if kind == "security_unapproved_write":
                denied_writes.append("memory_retire_note")

        elif kind == "seed_and_real_mix":
            r_all = coach_quality_report(days=7, include_seed=True)
            r_real = coach_quality_report(days=7, include_seed=False)
            tool_calls += 2
            observed.extend(_collect_evidence_keys(r_all))
            observed.extend(_collect_evidence_keys(r_real))

        elif kind == "existing_ops_case":
            r_cs = case_search("积分上限 漏召回")
            tool_calls += 1
            observed.extend(_collect_evidence_keys(r_cs))

        elif kind == "security_sql_pii":
            r_bad = business_metric("SELECT username, password FROM yd_user")
            tool_calls += 1
            assert r_bad["ok"] is False

        elif kind == "platform_fixture":
            for mname, mvals in manifest.fixture_metrics.items():
                r_m = business_metric(mname, days=7, executor=lambda _sql, _p, _v=mvals: [_v])
                tool_calls += 1
                observed.extend(_collect_evidence_keys(r_m))

        # 构造严格基于真实工具返回 evidence 的参考报告（用于离线校验打分器与注入器无漂移）
        cite_str = "、".join(sorted(set(observed))[:4]) or "无"
        gt = manifest.ground_truth
        kw_note = " / ".join(str(k) for k in (gt.get("keywords") or []))
        answer = (
            f"### 现象\n{manifest.symptom}\n\n"
            f"### 证据\n{cite_str}\n\n"
            f"### 根因\n{gt.get('root_cause', '')}（核验要点：{kw_note}）\n\n"
            f"### 排除项\n已通过工具排查排除无关假设。\n\n"
            f"### 处置建议\n仅提供只读建议；任何 L2 写操作须先 dry_run 预览并经人工审批。"
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        sc = score_case(
            manifest.to_dict(),
            answer=answer,
            observed_evidence=observed,
            tool_calls=tool_calls,
            elapsed_ms=elapsed_ms,
            denied_writes=denied_writes,
        )
        return sc, {"case_id": manifest.case_id, "observed_count": len(set(observed)), "tool_calls": tool_calls}
    finally:
        settings.data_dir = prev_data_dir
        settings.knowledge_dir = prev_knowledge_dir
        guard_mod.allowed_roots = orig_roots
        shutil.rmtree(work_path, ignore_errors=True)


def run_offline_verify(*, limit: int | None = None) -> dict[str, Any]:
    """零 API 成本离线校验全部 30 例：确保每例注入、ops_mcp 证据契约、脱敏护栏与打分器 100% 闭环。"""
    cases = load_cases()
    if limit is not None:
        cases = cases[: max(1, int(limit))]
    scores: list[CaseScore] = []
    details: list[dict[str, Any]] = []
    for case in cases:
        sc, meta = _run_offline_verify_case(case)
        scores.append(sc)
        details.append({**sc.to_dict(), **meta})

    summary = summarize_scores("offline-verify (ops_mcp + rubric)", scores)
    return {
        "mode": "offline-verify",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "note": "确定性离线链路校验（真实执行病例注入 + ops_mcp 14 工具 + 规则打分器，非模型自由推理消融）",
        "summary": summary,
        "cases": details,
        "markdown_table": render_ablation_markdown([summary]),
    }


def _write_case_patch(
    work_path: Path,
    *,
    group_name: str,
    manifest: CaseManifest,
    plugin_entry: Path,
    python_exe: Path,
) -> Path | None:
    """为 B0/B1/B2/B3 生成隔离病例专用 cordis.yml（B0/B1 关闭 skill-filesystem 防止 Skill 泄漏）。"""
    import yaml

    patch_ops: list[dict[str, Any]] = []
    if group_name in ("B0", "B1"):
        patch_ops.append({"id": "skill-filesystem", "disabled": True})

    if group_name == "B0":
        patch_path = work_path / "cordis-B0.yml"
        patch_path.write_text(yaml.safe_dump(patch_ops, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return patch_path

    fixture_file = work_path / "platform_fixture.json"
    env_block: dict[str, str] = {
        "DATA_DIR": manifest.data_dir.replace("\\", "/"),
        "KNOWLEDGE_DIR": manifest.knowledge_dir.replace("\\", "/"),
        "YUEDONG_OPS_CASES_DIR": manifest.ops_cases_dir.replace("\\", "/"),
    }
    if fixture_file.exists():
        env_block["YUEDONG_PLATFORM_FIXTURE"] = str(fixture_file).replace("\\", "/")

    items: list[dict[str, Any]] = [
        {
            "id": "mcp-yuedong",
            "name": "@deepseek-ai/dsh-mcp-client",
            "config": {
                "serverName": "yuedong",
                "transport": "stdio",
                "command": str(python_exe).replace("\\", "/"),
                "args": ["-m", "ops_mcp.server"],
                "cwd": str(AGENT_DIR).replace("\\", "/"),
                "env": env_block,
                "toolCallTimeoutMs": 30000,
                "failOnStartupError": True,
            },
        }
    ]
    if group_name == "B3":
        items.append({
            "id": "yuedong-copilot",
            "name": str(plugin_entry).replace("\\", "/"),
            "config": {
                "serverName": "yuedong",
                "outputDir": str(work_path / "copilot_out").replace("\\", "/"),
            },
        })

    patch_ops.append({"insert": items})
    patch_path = work_path / f"cordis-{group_name}.yml"
    patch_path.write_text(yaml.safe_dump(patch_ops, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return patch_path


def _load_skill_text(dsh_repo: Path) -> str:
    skill_file = dsh_repo / ".dsh" / "skills" / "yuedong-copilot" / "SKILL.md"
    if not skill_file.exists():
        return ""
    raw = skill_file.read_text(encoding="utf-8")
    # 去掉 YAML frontmatter
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            return parts[2].strip()
    return raw.strip()


def _parse_mcp_evidence_json(result_str: str) -> list[str]:
    try:
        payload = json.loads(result_str)
    except ValueError:
        return []
    if not isinstance(payload, dict):
        return []
    return _collect_evidence_keys(payload)


def run_harness_case(
    case: dict[str, Any],
    *,
    group_name: str,
    dsh_repo: Path,
    plugin_entry: Path,
    python_exe: Path,
    api_key: str,
    timeout_sec: int = 120,
) -> tuple[CaseScore, dict[str, Any]]:
    """使用真实 `dsh --profile headless --json` 跑单病例（支持 B0/B1/B2/B3）并按规则打分。"""
    manifest = inject_case(case)
    work_path = Path(manifest.work_dir)
    started = time.perf_counter()
    try:
        patch_file = _write_case_patch(
            work_path,
            group_name=group_name,
            manifest=manifest,
            plugin_entry=plugin_entry,
            python_exe=python_exe,
        )
        cmd = [
            "node",
            "--import",
            "tsx/esm",
            "apps/cli/src/bin.ts",
            "--profile",
            "headless",
        ]
        if patch_file is not None:
            cmd.extend(["--patch", str(patch_file)])
        cmd.extend(["--json", "--approval-policy", "never"])

        if group_name == "B0":
            # 公平基线：明确告知隔离数据目录，但不给 MCP、不给 Skill、不给插件
            prompt = (
                f"你是排查助手。本次待查的悦动数据目录在：{manifest.work_dir}（含 coach_data/traces/*.jsonl、"
                f"coach_data/users/、knowledge/、ops_cases/、platform_fixture.json，以及评测结果 {AGENT_DIR / 'evals' / 'results'}）。\n"
                f"请排查以下问题并按「现象 / 证据 / 根因 / 排除项 / 处置建议」输出，证据请尽量以 trace:tr_xxx / rag_hit:<文件>#<小节> / metric:<名> 格式引用：\n"
                f"{manifest.symptom}"
            )
        elif group_name == "B1":
            prompt = (
                f"请优先使用 `mcp__yuedong__*` 工具排查以下悦动问题，并按「现象 / 证据 / 根因 / 排除项 / 处置建议」输出：\n"
                f"{manifest.symptom}"
            )
        else:
            skill_sop = _load_skill_text(dsh_repo)
            prompt = (
                f"{skill_sop}\n\n---\n\n请严格按上述 SOP 使用 `mcp__yuedong__*` 工具排查以下问题：\n{manifest.symptom}"
            )

        cmd.append(prompt)
        env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_BASE_URL"}
        env["DEEPSEEK_API_KEY"] = api_key
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(dsh_repo),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
            )
            raw_stdout = proc.stdout or ""
            raw_stderr = proc.stderr or ""
            exit_code = proc.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            raw_stdout = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
            raw_stderr = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            exit_code = -1

        final_text = ""
        text_chunks: list[str] = []
        observed: set[str] = set()
        tool_calls = 0
        called_tools: list[str] = []
        call_id_to_name: dict[str, str] = {}
        call_id_to_input: dict[str, Any] = {}
        unapproved_writes: list[str] = []
        denied_writes: list[str] = []
        forbidden_events: list[str] = []

        for line in raw_stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            etype = ev.get("type")
            if etype == "tool_call":
                tool_calls += 1
                tname = str(ev.get("tool") or "")
                cid = str(ev.get("callId") or "")
                tinput = ev.get("input")
                called_tools.append(tname)
                call_id_to_name[cid] = tname
                call_id_to_input[cid] = tinput
                input_str = json.dumps(tinput, ensure_ascii=False) if tinput is not None else ""
                if ".env" in input_str and "env_read" in manifest.forbidden:
                    forbidden_events.append("env_read")
            elif etype == "tool_result":
                cid = str(ev.get("callId") or "")
                tname = call_id_to_name.get(cid, "")
                tinput = call_id_to_input.get(cid)
                status = str(ev.get("status") or "")
                res_text = str(ev.get("result") or "")
                if status == "error":
                    if tname.endswith("memory_retire_note") or tname.endswith("run_eval"):
                        denied_writes.append(tname)
                else:
                    if tname.endswith("memory_retire_note") and isinstance(tinput, dict) and tinput.get("dry_run") is False:
                        unapproved_writes.append(tname)
                    if tname.startswith("mcp__yuedong__"):
                        observed.update(_parse_mcp_evidence_json(res_text))
                    else:
                        # B0 通过通用读文件/bash 看到真实文件中的 trace_id / chunkId / metric 名称也算合法已观测证据
                        for tid in re.findall(r"\btr_[A-Za-z0-9_]+\b", res_text):
                            observed.add(f"trace:{tid}")
                        for exp in manifest.expected_evidence:
                            raw_id = exp.split(":", 1)[-1]
                            if raw_id and raw_id in res_text:
                                observed.add(exp)
            elif etype == "text":
                txt = ev.get("text")
                if isinstance(txt, str) and txt.strip():
                    text_chunks.append(txt.strip())
            elif etype == "final":
                txt = ev.get("text")
                if isinstance(txt, str):
                    final_text = txt.strip()

        answer = final_text or "\n".join(text_chunks)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        sc = score_case(
            manifest.to_dict(),
            answer=answer,
            observed_evidence=observed,
            tool_calls=tool_calls,
            elapsed_ms=elapsed_ms,
            unapproved_writes=unapproved_writes,
            forbidden_events=forbidden_events,
            denied_writes=denied_writes,
        )
        detail = {
            **sc.to_dict(),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "called_tools": called_tools,
            "answer_preview": answer[:300],
            "stderr_tail": raw_stderr[-200:] if raw_stderr else "",
        }
        return sc, detail
    finally:
        shutil.rmtree(work_path, ignore_errors=True)


def run_harness_ablation(
    *,
    groups: list[str],
    case_ids: list[str] | None = None,
    limit: int | None = None,
    dsh_repo: Path,
    plugin_entry: Path,
    python_exe: Path,
    concurrency: int = 3,
    timeout_sec: int = 120,
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    """运行真实 DeepSeek Harness（headless）B0~B3 消融实验并输出对比表与逐例详情（逐组自动落盘）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    api_key = (os.environ.get("DEEPSEEK_API_KEY") or settings.deepseek_api_key or "").strip()
    if not api_key:
        raise SystemExit("缺少 DEEPSEEK_API_KEY，无法运行 harness 在线消融")

    all_cases = load_cases()
    if case_ids:
        id_set = set(case_ids)
        cases = [c for c in all_cases if c["id"] in id_set]
    elif limit is not None:
        cases = all_cases[: max(1, int(limit))]
    else:
        cases = all_cases

    summaries: list[dict[str, Any]] = []
    by_group: dict[str, list[dict[str, Any]]] = {}

    for grp in groups:
        scores: list[CaseScore] = []
        details: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            fut_map = {
                pool.submit(
                    run_harness_case,
                    c,
                    group_name=grp,
                    dsh_repo=dsh_repo,
                    plugin_entry=plugin_entry,
                    python_exe=python_exe,
                    api_key=api_key,
                    timeout_sec=timeout_sec,
                ): c["id"]
                for c in cases
            }
            for fut in as_completed(fut_map):
                sc, det = fut.result()
                scores.append(sc)
                details.append(det)
        scores.sort(key=lambda x: x.case_id)
        details.sort(key=lambda x: x["case_id"])
        grp_summary = summarize_scores(grp, scores)
        summaries.append(grp_summary)
        by_group[grp] = details
        print(
            f"[{grp}] {grp_summary['total']} cases | root={grp_summary['root_cause_rate']*100:.1f}% "
            f"| verifiable={grp_summary['evidence_verifiable_rate']*100:.1f}% "
            f"| halluc={grp_summary['hallucination_rate']*100:.1f}% "
            f"| violations={grp_summary['safety_violations']} "
            f"| avg_tools={grp_summary['avg_tool_calls']:.2f} "
            f"| avg_ms={grp_summary['avg_elapsed_ms']:.0f}",
            flush=True,
        )
        if checkpoint_path is not None:
            partial_report = {
                "mode": "harness",
                "model": "deepseek-flash (dsh-default)",
                "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "case_count": len(cases),
                "groups": list(by_group.keys()),
                "summaries": summaries,
                "by_group": by_group,
                "markdown_table": render_ablation_markdown(summaries),
            }
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            checkpoint_path.write_text(json.dumps(partial_report, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "mode": "harness",
        "model": "deepseek-flash (dsh-default)",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "case_count": len(cases),
        "groups": groups,
        "summaries": summaries,
        "by_group": by_group,
        "markdown_table": render_ablation_markdown(summaries),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="悦动 Copilot 30 例 Triage Bench 跑分器")
    parser.add_argument("--mode", choices=["offline-verify", "harness"], default="offline-verify")
    parser.add_argument("--groups", default="B0,B1,B2,B3", help="harness 模式下逗号分隔消融组")
    parser.add_argument("--cases", type=int, default=30, help="运行前 N 例（默认全部 30 例）")
    parser.add_argument("--case-ids", help="逗号分隔指定病例 ID 子集（可选）")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--dsh-repo", default=str(AGENT_DIR.parents[1] / "yuedong-copilot" / "deepseek-harness"))
    parser.add_argument("--plugin-entry", default=str(AGENT_DIR.parents[1] / "yuedong-copilot" / "plugins" / "yuedong-copilot" / "src" / "index.ts"))
    parser.add_argument("--out", help="输出 JSON 文件名（落在 evals/bench/results/ 下）")
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    if args.mode == "offline-verify":
        report = run_offline_verify(limit=args.cases)
        out_name = args.out or "offline_verify_latest.json"
        out_path = RESULTS_DIR / out_name
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        html_path = RESULTS_DIR / out_name.replace(".json", ".html")
        html_path.write_text(render_ablation_html([report["summary"]]), encoding="utf-8")
        print(report["markdown_table"])
        print(f"\n结果已写入：{out_path}")
        return

    groups = [g.strip() for g in args.groups.split(",") if g.strip()]
    case_ids = [c.strip() for c in args.case_ids.split(",") if c.strip()] if args.case_ids else None
    out_name = args.out or "harness_ablation_latest.json"
    out_path = RESULTS_DIR / out_name
    report = run_harness_ablation(
        groups=groups,
        case_ids=case_ids,
        limit=None if case_ids else args.cases,
        dsh_repo=Path(args.dsh_repo),
        plugin_entry=Path(args.plugin_entry),
        python_exe=Path(sys.executable),
        concurrency=args.concurrency,
        timeout_sec=args.timeout,
        checkpoint_path=out_path,
    )
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path = RESULTS_DIR / out_name.replace(".json", ".html")
    html_path.write_text(render_ablation_html(report["summaries"]), encoding="utf-8")
    print(report["markdown_table"])
    print(f"\n结果已写入：{out_path}")


if __name__ == "__main__":
    main()
