# 嵌入芋道时工作台主题与布局跟随宿主

## 简介

工作台嵌入芋道门户时主题和高度曾与宿主不一致，出现浅色页面套在暗色宿主中、宿主容器里出现双层滚动条的问题。本记录保留当时的宿主主题桥接、布局与移动端适配选择。


状态：implemented
类型：feature
Owner：frontend/src/shared/model/theme.js

## 问题

工作台嵌入芋道门户时自行保存主题、默认浅色，宿主切暗色后工作台仍是浅色；`HostedLayout` 固定 `min(80dvh, 960px)` 高度并自带滚动，套在宿主容器里出现双层滚动条。

## 决策

### 实现方案

- 桥接协议升到 `bridgeVersion: 2`，`mountStudio` 的 bridge 增加 `theme: { isDark(), subscribe(cb) }`，`app/main.js` 把它放进 `themeEnvironment`。
- `theme.js` 发现宿主主题时 `hostControlled=true`：明暗只取宿主值并随订阅更新，`setTheme/toggleTheme` 不生效、不写本地偏好；`UserInfoComponent` 在宿主控制时隐藏主题切换。
- `HostedLayout` 改为 `height: 100%`，由宿主页给定可用高度并只保留一层滚动；「我的会话」按钮改用 `a-button`。
- 芋道宿主页（`yudao-yuxi-admin-vue3/src/views/ai-platform/studio/index.vue`）负责传入主题、校验 `build.json.bridgeVersion` 并计算容器高度。
- 宿主适配分两层：`shared/lib/hosting.js` 保存宿主注入的状态（桥接对象、授权菜单 `granted`、路由到菜单的 `featureFor`、按租户与员工隔离的 `nativeStorage`），不发 HTTP；`apis/hosted_transport.js` 只负责嵌入模式的请求转发与身份头。组件和模块从 `shared` 取能力，HTTP 仍只在 `apis`。上游组件里的芋道专属文案改由宿主经 `bridge.copy` 注入。

## 替代方案

把工作台改用 Element Plus：改动面覆盖全部上游页面，破坏与上游的可合并性。

## 后果

独立模式行为不变。宿主与工作台的 `bridgeVersion` 不一致时宿主拒绝挂载，部署必须使用同一版本构建。

## 验证

- `test/unit/theme.test.js` 新增用例：本地保存 light、宿主为暗色时初始为暗色；宿主切换后根节点 class 同步；宿主控制下本地切换无效且不写存储。原有两条独立模式用例保持通过。
- `test/unit/hosting.test.js`：独立模式不限制菜单、嵌入模式只放行授予能力；存储按 `租户:员工` 隔离且清空不影响宿主与其他身份；路由到菜单能力的映射。
- `pnpm run lint:check`、`pnpm run typecheck`、`pnpm run test:unit`（1070 条通过）与 `vite build --mode yudao` 通过。
