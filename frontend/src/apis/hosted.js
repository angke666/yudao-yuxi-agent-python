/** 嵌入模式的请求目标与宿主身份头：只读取宿主桥接状态，不发起请求。 */
import { hostContext, isHosted } from '../shared/lib/hosting.js'

/** 嵌入模式的请求目标：换成芋道代理路径并校验同源；独立模式原样返回。 */
export function nativeUrl(path) {
  if (!isHosted()) return path
  const url = new URL(path, location.origin)
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/'))
    throw new Error('工作台请求地址无效')
  return '/admin-api/ai-platform/studio' + url.pathname + url.search
}

/** 每次请求读取宿主注入的身份头，不持久化任何 Yuxi 凭据。 */
export function hostHeaders() {
  return isHosted() ? hostContext().headers() : {}
}
