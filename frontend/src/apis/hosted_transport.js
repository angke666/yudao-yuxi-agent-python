/** 嵌入模式的 HTTP 传输：每次请求读取宿主身份头，经芋道代理转发，不持久化 Yuxi 凭据。 */
import { hostHeaders, nativeUrl } from './hosted.js'
import { isHosted } from '../shared/lib/hosting.js'

export function nativeFetch(path, options = {}) {
  if (!isHosted()) {
    if (import.meta.env?.MODE === 'yudao') throw new Error('工作台已关闭')
    return fetch(path, options)
  }
  const headers = new Headers(options.headers)
  for (const [key, value] of Object.entries(hostHeaders())) headers.set(key, value)
  return fetch(nativeUrl(path), { ...options, headers, redirect: 'error' }).then(
    async (response) => {
      // 芋道框架在安全过滤器层拒绝（未登录、无菜单权限）时以 HTTP 200 + CommonResult 返回，早于工作台代理；
      // 这里把它还原为对应状态码。代理自身的错误已按真实状态码返回，并以 X-Yuxi-Native 标记引擎原始响应。
      if (
        response.ok &&
        !response.headers.has('X-Yuxi-Native') &&
        response.headers.get('content-type')?.includes('application/json')
      ) {
        const value = await response
          .clone()
          .json()
          .catch(() => null)
        if (
          value &&
          typeof value.code === 'number' &&
          value.code !== 0 &&
          'msg' in value &&
          'data' in value
        )
          return new Response(JSON.stringify({ detail: value.msg }), {
            status: [401, 403, 404, 409, 429].includes(value.code) ? value.code : 502,
            headers: { 'Content-Type': 'application/json' }
          })
      }
      return response
    }
  )
}
