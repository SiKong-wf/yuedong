-- 第二阶段示例数据：运动产品、优惠券
SET NAMES utf8mb4;
USE yuedong_product;

INSERT IGNORE INTO product_category (id, name, sort, status)
VALUES (1, '跑步装备', 1, 1),
       (2, '骑行装备', 2, 1),
       (3, '健身器材', 3, 1);

INSERT IGNORE INTO product
(id, category_id, name, subtitle, price, stock, sold, cover_url, images_json, detail, status)
VALUES (1001, 1, '轻量缓震跑鞋', '日常训练，轻盈回弹', 29900, 100, 0,
        'https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=600',
        '["https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=600"]',
        '<p>适合日常 5-10km 训练的轻量跑鞋。</p>', 1),
       (1002, 2, '骑行安全头盔', '透气轻量，城市通勤', 19900, 80, 0,
        'https://images.unsplash.com/photo-1558981806-ec527fa84c39?w=600',
        '["https://images.unsplash.com/photo-1558981806-ec527fa84c39?w=600"]',
        '<p>城市骑行通勤头盔，带反光条。</p>', 1),
       (1003, 3, '加厚防滑瑜伽垫', '加厚 8mm，居家训练', 8900, 200, 0,
        'https://images.unsplash.com/photo-1592432678016-e910b452f9a2?w=600',
        '["https://images.unsplash.com/photo-1592432678016-e910b452f9a2?w=600"]',
        '<p>加厚防滑瑜伽垫，附收纳带。</p>', 1);

INSERT IGNORE INTO coupon
(id, name, discount_type, discount_value, threshold_amount, max_discount_amount,
 total_num, issue_num, used_num, user_limit, issue_begin_time, issue_end_time,
 term_days, term_begin_time, term_end_time, status)
VALUES (2001, '满200减30', 4, 3000, 20000, 0,
        1000, 0, 0, 1, '2026-11-01 00:00:00', '2026-12-31 23:59:59',
        30, NULL, NULL, 3),
       (2002, '无门槛10元券', 3, 1000, 0, 1000,
        500, 0, 0, 1, '2026-11-01 00:00:00', '2026-12-31 23:59:59',
        15, NULL, NULL, 3);
