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
