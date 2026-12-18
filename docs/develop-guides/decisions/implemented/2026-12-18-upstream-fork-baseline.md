# 与上游 Yuxi 的分叉基线与 v0.8.0 集成提交清单

## 简介

本仓从上游 Yuxi 分叉后，需要区分上游同步内容与本仓删减，才能在后续合并时判断哪些删除是有意为之。本记录固定了分叉基线与 v0.8.0 集成提交清单。


状态：implemented
类型：process
Owner：AGENTS.md

## 问题

本仓从上游 `xerrors/Yuxi` 分叉后，`08b50456`（Publish Yuxi v0.8.0 integration）一次改动 1177 个文件（+22,048 / −64,273）。本地没有 `upstream` remote，无法区分哪些是同步上游、哪些是本仓自有删减，后续合并上游时缺少依据。

## 决策

### 实现方案

- 上游 remote：`upstream = https://github.com/xerrors/Yuxi.git`，跟踪 `main`。分叉基线为 `ba927454`（上游 #1233），由 `git merge-base HEAD upstream/main` 在 2026-12-18 实测得到；当时上游 `main` 比基线多 39 个提交（tip `5a8faa85`）。
- `08b50456` 的唯一父提交就是 `ba927454`，所以它相对上游的全部差异都是本仓集成改动。按「删除的文件在上游 `main` 是否仍存在」分类：

| 范围 | 删除数 | 上游仍存在（本仓主动移除） | 上游也已不存在 |
|---|---|---|---|
| `docs/develop-guides/decisions` | 82 | 82 | 0 |
| `backend/test`、`frontend/test` | 121 | 72 | 49 |
| `backend/yuxi`、`frontend/src` | 94 | 77 | 17 |

  另有 835 个文件修改、19 个新增、6 个重命名。

- 含义：82 份决策记录全部是本仓移除（上游仍保留），合并上游时会以「上游修改、本仓删除」冲突出现，应保持删除；源码与测试中「上游仍存在」的 149 个文件同理。17 个源码和 49 个测试文件上游也已删除，合并时不会冲突。
- 复核命令：

```bash
git fetch upstream main --no-tags
git merge-base HEAD upstream/main
git diff --name-only --diff-filter=D ba927454 08b50456 -- <范围> \
  | while read f; do git cat-file -e upstream/main:"$f" 2>/dev/null && echo "$f"; done
```

## 替代方案

把 `08b50456` 拆回逐项提交：历史已发布，改写会破坏下游检出与三仓版本锁。

## 后果

清单只说明删除来源，不判断每项删除的业务理由；需要恢复某项上游能力时，从上游 `main` 取对应文件并补本仓决策记录。`upstream` remote 是本地配置，新检出需按 AGENTS.md 重新添加。

## 验证

2026-12-18 在本机执行上述命令：merge-base 为 `ba9274544909073999e9ec9014926f0f37070f06`，三个范围的计数与上表一致。 同日再次 fetch 后上游 `main` 仍为 `5a8faa85`（相对基线 39 个提交）；在临时工作树试合并产生 543 个冲突，当前采用选择性整合，范围与暂缓项见 `2026-12-18-upstream-sync-5a8faa85.md`。
