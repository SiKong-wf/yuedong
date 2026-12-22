/*
 * 积分服务 Redis key 常量。
 * 职责：集中定义日积分计数、签到 BitMap、赛季榜 ZSet 的 key 前缀与拼接规则，避免各处硬编码。
 * 所属层：constants（基础设施）。
 * 被谁调用：PointsService（日计数）、SignService / SignReconcileService（签到位图）、
 *           BoardService / BoardArchiveService（榜单与锁）、SignRecordCleanupService（清理锁）。
 * 依赖：无。
 */
package com.yuedong.points.constants;

/**
 * 各常量均为「前缀 + 业务段」，调用方追加日期、用户或赛季后缀：
 * <ul>
 *   <li>{@link #BOARD_TOTAL}：ZSet，member 为定宽反码编码的 userId（同分按 userId 升序），score 为赛季累计积分，
 *       key 形如 {@code yuedong:board:total:v2:{seasonId}}；</li>
 *   <li>{@link #DAILY_TOTAL}：Hash，field=sportRecordId、value=实发积分（空日回填哨兵 {@code _init=0}），
 *       key 形如 {@code yuedong:points:daily:total:{yyyy-MM-dd}:{userId}}；</li>
 *   <li>{@link #SIGN}：BitMap，第 n-1 位表示当月第 n 天是否签到，key 形如 {@code yuedong:sign:{userId}:{yyyyMM}}。</li>
 * </ul>
 * 约束：key 上线后即与线上数据绑定，修改会导致历史计数与签到缓存失效，需谨慎。
 */
public interface RedisKeys {
    String PREFIX = "yuedong:";
    String BOARD_TOTAL = PREFIX + "board:total:v2:";
    // 日计数 key 由 Lua 脚本 add_points.lua 原子读改写，TTL 在脚本内统一设为 2 天。
    String DAILY_TOTAL = PREFIX + "points:daily:total:";
    String SIGN = PREFIX + "sign:";
    // 签到位图按自然月精准过期：次月 1 号 06:00 起叠加 [0, 7200) 秒随机抖动（06:00~08:00 离散释放），
    // 既保证 28~31 天全月及跨月凌晨对账/清理窗口不过期，又避免零点集中淘汰抖动与跨月冗余驻留。
    int SIGN_EXPIRE_NEXT_MONTH_HOUR = 6;
    long SIGN_EXPIRE_JITTER_SECONDS = 7200L;
}
