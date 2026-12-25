/**
 * 后端接口集中定义。
 * 职责：把各微服务的 HTTP 接口按业务域分组导出，页面只调用这里的具名函数，
 * 不直接写路径；统一走 request.js 实例（自动带 token、自动解包 data）。
 * 被谁引用：store.js（登录与当前用户）、各 views/*.vue 页面。
 * 说明：request.js 已把响应解包为 data，因此这里返回的 Promise 结果就是业务数据本身。
 */
import request from './request'

// 认证与用户：登录、注册、当前用户资料、修改密码与头像上传
export const login = (data) => request.post('/auth/login', data)
export const register = (data) => request.post('/auth/register', data)
export const getMe = () => request.get('/user/me')
export const updateMyProfile = (data) => request.patch('/user/me', data)
export const changePassword = (data) => request.post('/user/me/password', data)
export const uploadAvatar = (file) => {
  const formData = new FormData()
  formData.append('file', file)
  // 不手动设置 Content-Type，交给浏览器生成带 boundary 的 multipart 头
  return request.post('/user/me/avatar', formData, { timeout: 30000 })
}

// 运动记录：我的运动、新增、分页查询、详情、删除（物理删除并扣回积分）
export const getMySports = (params) => request.get('/sport/my-types', { params })
export const createMySport = (data) => request.post('/sport/my-types', data)
export const updateMySport = (id, data) => request.put(`/sport/my-types/${id}`, data)
export const deleteMySport = (id) => request.delete(`/sport/my-types/${id}`)
export const enableMySport = (id) => request.put(`/sport/my-types/${id}/enable`)
export const createSportRecord = (data) => request.post('/sport/records', data)
export const getSportRecords = (params) => request.get('/sport/records/page', { params })
// 按运动记录 id 批量查询该次实际入账积分
export const getSportRecordPoints = (recordIds) =>
  request.get('/points/records/sport-points', { params: { recordIds: recordIds.join(',') } })
export const getSportRecord = (id) => request.get(`/sport/records/${id}`)
export const deleteSportRecord = (id) => request.delete(`/sport/records/${id}`)

// 积分与签到：今日积分汇总、积分流水分页、签到、按月查询签到记录
export const getTodayPoints = () => request.get('/points/today')
export const getPointsRecords = (params) => request.get('/points/records/page', { params })
export const sign = () => request.post('/sign-records')
export const getSignRecords = (month) => request.get('/sign-records', { params: { month } })

// 赛季榜单：总分榜分页、我的排名、赛季列表
export const getBoard = (params) => request.get('/boards/total', { params })
export const getMyRank = (seasonId) => request.get('/boards/total/my-rank', { params: { seasonId } })
export const getSeasons = () => request.get('/boards/seasons')

// 管理端：运动记录分页（只读）
export const getAdminRecords = (params) => request.get('/admin/records/page', { params })

// 商城商品（用户端）：分页、详情、分类
export const getProducts = (params) => request.get('/products/page', { params })
export const getProduct = (id) => request.get(`/products/${id}`)
export const getProductCategories = () => request.get('/products/categories')

// 限时秒杀（用户端）：活动列表、签发防伪抢购令牌、提交抢购、轮询排队结果
export const getSeckillList = () => request.get('/seckill/list')
export const issueSeckillToken = (seckillId) => request.post(`/seckill/${seckillId}/token`)
export const submitSeckillOrder = (seckillId, data) => request.post(`/seckill/${seckillId}/order`, data)
export const getSeckillOrderResult = (orderId) => request.get(`/seckill/orders/${orderId}/result`)

// 优惠券（用户端）：可领取列表、签发防伪领券令牌、领取、领券回执查询、我的优惠券分页
export const getAvailableCoupons = () => request.get('/user-coupons/available')
export const issueCouponToken = (couponId) => request.post(`/user-coupons/${couponId}/token`)
export const receiveCoupon = (couponId, requestId) =>
  request.post('/user-coupons/' + couponId + '/receive', null, { params: { requestId } })
export const getCouponReceipt = (id) => request.get('/user-coupons/receipts/' + id)
export const getMyCoupons = (params) => request.get('/user-coupons/page', { params })

// 订单：创建、支付（模拟）、取消、分页、详情
export const createOrder = (data) => request.post('/orders', data)
export const payOrder = (orderId) => request.post(`/orders/${orderId}/pay`)
export const cancelOrder = (orderId) => request.post(`/orders/${orderId}/cancel`)
export const getOrders = (params) => request.get('/orders/page', { params })
export const getOrder = (orderId) => request.get(`/orders/${orderId}`)

// 管理端：商品维护、增量调库存与上下架（status/delta 通过 query 传递，请求体为空）
export const getAdminProduct = id => request.get('/admin/products/' + id)
export const getAdminProducts = (params) => request.get('/admin/products/page', { params })
export const saveProduct = (data) => request.post('/admin/products', data)
export const updateProduct = (id, data) => request.put(`/admin/products/${id}`, data)
export const adjustProductStock = (id, delta) => request.put(`/admin/products/${id}/stock`, null, { params: { delta } })
export const changeProductStatus = (id, status) => request.put(`/admin/products/${id}/status`, null, { params: { status } })

// 管理端：秒杀活动维护与预热发布
export const getAdminSeckillList = () => request.get('/admin/seckill/list')
export const createSeckill = (data) => request.post('/admin/seckill', data)
export const publishSeckill = (id) => request.put(`/admin/seckill/${id}/publish`)
export const reheatSeckill = (id) => request.put(`/admin/seckill/${id}/reheat`)
export const offlineSeckill = (id) => request.put(`/admin/seckill/${id}/offline`)

// 管理端：优惠券创建、独立预热、启用发放、校准预热、暂停发放
export const getAdminCoupons = () => request.get('/admin/coupons/list')
export const saveCoupon = (data) => request.post('/admin/coupons', data)
export const preheatCoupon = (id) => request.put(`/admin/coupons/${id}/preheat`)
export const issueCoupon = (id) => request.put(`/admin/coupons/${id}/issue`)
export const reheatCoupon = (id) => request.put(`/admin/coupons/${id}/reheat`)
export const pauseCoupon = (id) => request.put(`/admin/coupons/${id}/pause`)

// 管理端：赛季创建与结束
export const getAdminSeasons = () => request.get('/admin/seasons')
export const createSeason = (data) => request.post('/admin/seasons', data)
export const closeSeason = (id) => request.put(`/admin/seasons/${id}/close`)

// 管理端：用户分页、启用/禁用、切换角色
export const getAdminUsers = (params) => request.get('/admin/users/page', { params })
export const updateUserStatus = (id, status) => request.put(`/admin/users/${id}/status`, { status })
export const updateUserRole = (id, role) => request.put(`/admin/users/${id}/role`, { role })
