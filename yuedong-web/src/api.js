import request from './request'

export const login = (data) => request.post('/auth/login', data)
export const register = (data) => request.post('/auth/register', data)
export const getMe = () => request.get('/user/me')

export const getSportTypes = () => request.get('/sport/types')
export const createSportRecord = (data) => request.post('/sport/records', data)
export const getSportRecords = (params) => request.get('/sport/records/page', { params })
export const getSportRecord = (id) => request.get(`/sport/records/${id}`)
export const deleteSportRecord = (id) => request.delete(`/sport/records/${id}`)

export const getTodayPoints = () => request.get('/points/today')
export const getPointsRecords = (params) => request.get('/points/records/page', { params })
export const sign = () => request.post('/sign-records')
export const getSignRecords = (month) => request.get('/sign-records', { params: { month } })

export const getBoard = (params) => request.get('/boards/total', { params })
export const getMyRank = (seasonId) => request.get('/boards/total/my-rank', { params: { seasonId } })
export const getSeasons = () => request.get('/boards/seasons')

export const getRules = () => request.get('/admin/sport/rules')
export const saveRule = (data) => request.post('/admin/sport/rules', data)
export const updateRule = (id, data) => request.put(`/admin/sport/rules/${id}`, data)
export const getAdminRecords = (params) => request.get('/admin/records/page', { params })
export const auditRecord = (id, data) => request.put(`/admin/records/${id}/audit`, data)

export const getProducts = (params) => request.get('/products/page', { params })
export const getProduct = (id) => request.get(`/products/${id}`)
export const getProductCategories = () => request.get('/products/categories')

export const getAvailableCoupons = () => request.get('/user-coupons/available')
export const receiveCoupon = (couponId) => request.post(`/user-coupons/${couponId}/receive`)
export const getMyCoupons = (params) => request.get('/user-coupons/page', { params })

export const createOrder = (data) => request.post('/orders', data)
export const payOrder = (orderId) => request.post(`/orders/${orderId}/pay`)
export const cancelOrder = (orderId) => request.post(`/orders/${orderId}/cancel`)
export const getOrders = (params) => request.get('/orders/page', { params })
export const getOrder = (orderId) => request.get(`/orders/${orderId}`)

export const getAdminProducts = (params) => request.get('/admin/products/page', { params })
export const saveProduct = (data) => request.post('/admin/products', data)
export const updateProduct = (id, data) => request.put(`/admin/products/${id}`, data)
export const changeProductStatus = (id, status) => request.put(`/admin/products/${id}/status`, null, { params: { status } })

export const getAdminCoupons = () => request.get('/admin/coupons/list')
export const saveCoupon = (data) => request.post('/admin/coupons', data)
export const issueCoupon = (id) => request.put(`/admin/coupons/${id}/issue`)
export const pauseCoupon = (id) => request.put(`/admin/coupons/${id}/pause`)

export const getAdminSeasons = () => request.get('/admin/seasons')
export const createSeason = (data) => request.post('/admin/seasons', data)
export const closeSeason = (id) => request.put(`/admin/seasons/${id}/close`)
