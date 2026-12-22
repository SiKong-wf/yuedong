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
    // 签到位图保留天数：位图按月分 key，只需覆盖当月；留 40 天缓冲以跨过月末与次月初的查询。
    // 与签到表的按月清理策略对齐——表只保留当月，位图也不再长期驻留。
    long SIGN_TTL_DAYS = 40L;
}
