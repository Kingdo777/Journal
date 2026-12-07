# 工作手记接口参考

## 调用约定

服务固定监听 `0.0.0.0:3002`，端口被占用时启动失败。本机请求使用 `http://127.0.0.1:3002`，局域网客户端使用 `http://<服务器的局域网 IP>:3002`。网页使用同源请求。除健康检查、下载和上传外，业务接口均为 `POST /api/<动作>`，正文是 UTF-8 JSON 对象，设置 `Content-Type: application/json`。普通 JSON 正文上限为 1.5 MiB。工作日期采用 `YYYY-MM-DD`，范围为 `2025-01-01` 至 `2036-12-31`，应用今天按北京时间计算。周计划按周一归组，首周键为 `2024-12-30`，实际工作日期从 `2025-01-01` 开始。所有数据属于当前工作手记，无须工作区参数。

成功通常是 HTTP 200 和 JSON。错误带 `{"error":"原因"}`，400 包括字段不符、对象不存在、版本已经更新。403 表示请求主机或来源校验失败，404 为资源不存在，415 为请求类型不支持。模型连接测试还要检查响应中的 `ok`。发生错误时先检查响应。确认写入状态未知时，按对应接口的重试约定处理。

以下命令读取运行中服务的状态和指定日期所在周的报告。查询本周时可传入应用返回的 `today`。

```sh
curl -sS http://127.0.0.1:3002/api/health
curl -sS http://127.0.0.1:3002/api/state -H 'Content-Type: application/json' -d '{}'
curl -sS http://127.0.0.1:3002/api/report.get -H 'Content-Type: application/json' -d '{"period":"week","day":"2026-11-30"}'
```

## 任务、周计划与进展

读 `state` 获取 ID。常规编辑携带对象最近一次读取的 `updated_at` 作为 `expected_updated_at`。提交后再读取展示所需状态。任务类型为 `short`、`long`、`ongoing` 或 `recurring`。状态为 `active`、`paused`、`dropped` 或 `done`。常设和周期任务可用前三项。

| HTTP 动作 | 请求字段 | 返回与约束 |
| --- | --- | --- |
| `GET /api/health` | 无 | `app, today, version` |
| `state` | 可选 `day, include_plan_calendar` | `today, tasks, plans, entries, events, plan_events, day_marks, calendar_days, calendar_years, settings, collector`。`day_marks` 列出选定周适用的手动标记 `{day,kind}`。`calendar_days` 按 ISO 日期提供节假日和调休的信息 `{kind,name}`，其中 `holiday` 为放假，`workday` 为补班。`calendar_years` 列出已收录官方年度调休安排的年份。`include_plan_calendar:true` 额外返回 `projected_plan_weeks`，以任务 ID 为键列出当前及未来自动排期的周一日期，供任务库与已保存的计划合并筛选。普通任务可以预览紧接本周的下一周。已启用周期自动排期的任务可预览后续排期。每个任务在同一周对应一条计划。计划行的标题、状态和截止日期取自任务，进展的 `plan_id` 指向相应任务的周计划记录。 |
| `day.mark` | `day, kind` | 返回 `{day,kind}`。`rest` 表示当天休息且无已确认进展，`overtime` 表示休息日加班，`null` 撤销当天的标记。只有今天及过去的周末或节假日放假日可以设置，调休上班的周末视为工作日。没有手动标记时，根据当天是否有进展显示加班或休息。后续补录或移动进展到休息日时，系统会同时清除该日的休息标记。 |
| `task.save` | 新建至少 `title`。编辑提供 `id`。可用 `detail, attachments, kind, parent_id, status, due, auto_plan, anchor, repeat_days, expected_updated_at`。 | `id, updated_at`。用 `parent_id:null` 设为独立任务。周期自动排期需要起始日和正整数天数。 |
| `task.status` | `id, status`，可传 `expected_updated_at, calendar_day` | 返回 `id, updated_at`。提供正在查看的日期 `calendar_day` 时，额外返回这项任务已保存的周计划及查看周的预排计划（`plans`），还有当前和未来自动排期的周一日期列表（`projected_plan_weeks`）。 |
| `task.pin` | `id, pinned`，可传 `expected_updated_at` | 只有 `parent_id` 为空的一级任务可以置顶。返回 `id, pinned, updated_at`。`pinned` 是布尔值，在 `state.tasks` 中可读取，默认为 `false`。用 `task.save` 将已置顶的任务移到其他任务下时，会自动取消置顶。 |
| `plan.save` | `task_id` 与 `new_task` 二选一。`new_task` 填新任务字段，如 `{"title":"核对报表"}`。可传 `week`（当前查看周内的日期，默认本周）。 | 将进行中的任务或子任务加入该周，已选入的任务返回相同计划标识。提供 `new_task` 时在一次提交中新建任务并加入周计划。返回 `id, task_id, updated_at`。 |
| `entry.save` | 新建用 `day, title` 和 `task_id` 或 `plan_id`。可选 `detail, attachments, source, client_token, is_key`。`is_key` 为布尔值，标记这条进展是否是关键节点。新建默认 false，编辑时省略则沿用原标记。编辑传 `id` 和变动字段，可传 `expected_updated_at`。 | `id, updated_at`。传 `task_id` 时复用或加入工作日期所在周的计划；传 `plan_id` 时须和进展日在同一周。新建重试使用原 `client_token`（1 至 256 字符）。编辑省略 `attachments` 会保留原附件。显式传入列表会替换整组。传 `include_changes=true` 可同时取得这条 `entry` 及其对应的 `plan`，字段与 `state` 一致。`view_day` 可指定当前查看的日期，缺省使用进展日期。 |

任务的 `detail` 是可选文本，`attachments` 是已上传文件的引用列表。`state.tasks` 返回文件的 `id, name`。已有任务默认详情为空字符串，附件为空列表。通过 `task.save` 编辑时省略字段会保留原值，传 `""` 或 `[]` 可分别清空详情或附件。传入附件列表时，以此替换任务的全部附件。

`state.tasks` 中的 `created_at` 是创建时间。当前已完成的任务通过 `completed_at` 返回最近一次进入完成状态的时间。重新打开任务或缺少对应历史记录时，该字段为 `null`。界面按北京时间展示。

换周时，上周计划中仍在进行的任务和子任务各自顺延到新一周。同一任务已在该周计划里时复用已有记录。已完成、挂起或放弃的任务停止顺延。已启用自动排期的周期任务按执行间隔生成该周计划。每条进展和进展附件仍归在原工作日期。

任务树最多三层。新建子任务或更换上级时，`parent_id` 指向进行中的一级或二级任务，从该上级到根任务的整条路径均须进行中。移动任务时，其下已有子任务也须能放入这三层。周计划中新建任务使用同一规则。

例如，单独修改任务截止日时，请求 `task.save` 的正文只需要从实际查询结果取出的 `id`、`expected_updated_at` 和用户指定的 `due`。为某项任务记录进展时，使用实际工作日期所在周的 `plan_id`。

## 报告、归档与附件

| HTTP 动作 | 请求字段 | 返回与用途 |
| --- | --- | --- |
| `report.get` | `period, day` | `period` 可取 `day, week, month, year`。返回起止日期、`through`、标题、`markdown`、`entries, plans, completions, reopened, upcoming, stats, archives` 等。月报、年报的 `markdown` 为已保存的 AI 正文，首次生成前为空字符串。`generated_at` 为 UTC 生成时间或 null，`can_generate` 指示本期是否有可用材料。旧客户端仍可按日读取。 |
| `report.generate` | `period`（`month` 或 `year`）、`day`，可选 `profile_id` | 按工作日期所属月或年生成报告。默认使用工作助手选中的模型。成功返回 `period, day, start, end, title, markdown, generated_at` 并保存正文；重新生成调用同一接口。失败保留已保存的报告。 |
| `assistant.report` | 可选 `period, day, profile_id` | 兼容已有客户端。对月报和年报显式请求生成，返回 `text, markdown, mode` 等字段。读取已生成的版本使用 `report.get`。 |
| `report.archive` | `period, day`，可选 `markdown, title, request_id` | 保存并返回快照 `id, period, start, end, title, markdown, created_at`。省略正文时归档当前版本。月报、年报须先生成。重试同一归档请求时沿用 `request_id`。 |
| `report.list` | `period, day` | `archives` 含该报告周期内的已保存版本。 |
| `report.snapshot` | `id` | 该版本保存时的正文与日期范围。 |
| `POST /api/upload?name=<编码后的文件名>` | 文件原始字节。可指定文件 MIME 类型。 | HTTP 201，返回 `id, name`。单个文件最大 32 MiB。把返回的对象放入任务或进展的 `attachments`，保存记录后即可按文件名下载。 |
| `GET /files/<文件ID>` | 文件 ID | 常用栅格图片在浏览器内显示，其他文件提供下载。模型通过工作记录获得文字上下文，上传的文件内容留在本机。 |

## 助手对话与操作卡

办公平台通过「设置 → 办公机器人」接入。配置页使用 `office.settings` 获取 `url, app_id, has_token, callback_path, lan_host, delivery_error`，使用 `office.save` 保存 `url, app_id, token`。相同连接可省略 Token 以继续使用已保存的凭据。更换服务或 APP ID 后，旧回调地址失效。

办公平台向生成的 `POST /api/office/callback/<随机密钥>` 发送 JSON 对象，字段为非空字符串 `sessionId` 和 `text`。HTTP 200 与 `{"ok":true}` 表示消息已入队。工作手记向配置的服务 URL 拼接 `/v1/messages`，以 `POST` 发送 JSON 对象 `{"sessionId":"原会话标识","text":"回复内容","format":"markdown"}`。认证信息放在 `x-app-id` 和 `x-app-token` 两个请求头中。同一会话内按收到顺序处理消息，并沿用文字确认流程。

| HTTP 动作 | 请求字段 | 行为 |
| --- | --- | --- |
| `assistant.chat` | `message`，可选 `profile_id, day, view_day, task_id, entry_id, history, attachments`。`history` 每项含 `role, content`，助手清单消息可附原回复的 `references`。`attachments` 使用本次上传返回的文件引用，只交给本机服务。 | `profile_id` 可指定本条消息使用的已配置连接，省略则采用当前连接。返回 `reply`，可带查询结果、进展草稿、操作预览或应用内导航。写入仍需确认。 |
| `assistant.execute` | `token` | 确认已有操作卡。采用服务端保存的动作和参数。同一张卡的重试沿用原 token。 |
| `assistant.cancel` | `token` | 取消待确认操作。取消后如需继续该项变更，重新生成预览。 |

尚无模型连接时，每条 `assistant.chat` 消息都会收到 HTTP 200，`reply` 为「模型不可用，请先添加模型。」，`navigation` 为 `{"page":"settings","focus":"models"}`，`drafts` 为空列表。

助手动作由服务器解释。下表中的 `task.list` 等查询动作通过 `assistant.chat` 使用。`reply` 是可直接渲染的 Markdown 正文。周计划用嵌套列表展示父子任务，跨日进展按日期分组。随回复返回的 `references` 按展示顺序标记对应记录，供后续对话定位「第二项」等指代。客户端可以在对应的助手历史消息里回传这些引用。操作卡的 `operation.summary_markdown` 用于 Markdown 展示，`operation.summary` 提供纯文本摘要。HTTP 客户端若要读取完整任务或进展数据，可直接请求 `/api/state`。

例如，在助手中输入 `操作 task.list {"status":"active","query":"验收"}` 可按名称查进行中的验收任务。下面的请求只生成新建任务预览。

```json
{"message":"操作 task.save {\"title\":\"校验报表\",\"kind\":\"short\"}"}
```

预览的 `operation` 含 `token, action, title, summary, params`。用户核对后，页面调用 `assistant.execute` 并发送 `{"token":"刚刚返回的 token"}`。执行结果含 `reply, result`。查询直接返回答复。相关对象在预览后已变化时，服务会要求重新预览。不要用修改 token 或直接调用底层写接口来复用失效的确认。

| 助手动作 | 接受的参数与用途 |
| --- | --- |
| `work.record` | 传 `title`（实际进展）及 `task_id`（已有）或 `task_title`（新建）之一。可传 `day, detail, plan_id, task_kind, complete_task, attachments, is_key`。新任务默认短期，`task_kind` 只用于新任务。按工作日期复用该任务当周的计划记录，未选入时在确认卡列出加入周计划。附件取自本次上传。用户明确完成短期或长期任务本身时可设 `complete_task:true`。确认后在一次事务中保存并返回 `task_id, plan_id, entry_id`。 |
| `task.list` | 可按 `id, query, parent_id, status, kind, pinned` 查询。按 ID 或关键词查询时，结果也会列出任务详情和关联的文件名。 |
| `plan.list` | 可按 `id, query, task_id, week, status` 查询。按列表查询时默认本周。 |
| `entry.list` | 可按 `id, query, task_id, plan_id, day, is_key` 查询。`query` 匹配标题或正文。默认覆盖所有工作日期。 |
| `day.list` | 用 `day` 查询某天的标记，或用 `week` 查询指定工作周的标记。默认查询当前对话日期所在周。 |
| `day.mark` | 用 `day, kind` 预览设置、切换或撤销日期标记。确认后保存，参数与同名 HTTP 动作一致。 |
| `task.save, task.status, task.pin` | 使用前面列出的业务字段。`task.save` 可设置任务详情，当前消息上传的文件会追加到任务附件。设置任务状态时只传 `id, status`。服务端记录卡片生成时的对象状态，不需要模型传 `expected_updated_at`。 |
| `plan.save` | 已有任务用 `task_id`。新建任务用 `new_task`，在已有父任务下创建时填 `new_task.parent_id`。同时新建父、子任务并将子任务加入周计划时，传 `new_parent`、`new_task` 和所选周的 `week`。例如 `{"new_parent":{"title":"月末结账"},"new_task":{"title":"复核发票"},"week":"2026-11-30"}`。确认这张卡后，服务在一次事务中完成三步；结果中 `parent_id` 为父任务、`task_id` 为子任务、`id` 为周计划记录。 |
| `entry.save` | 可用 `id, task_id, plan_id, day, title, detail, is_key`，新进展必须关联周计划任务，并提供工作日与标题。服务端从聊天请求附加已上传文件引用，修订时将其与原附件去重合并。 |
| `report.get, report.list, report.snapshot` | 指定报告周期和日期，或提供已归档快照的 ID。 |
| `report.archive` | 可用 `period, day, title`。服务端在预览时冻结正式报告正文，确认后归档。 |
| `model.save, model.test` | 助手保存连接时可用 `id, name, provider, base_url, model`。新地址由用户明确提供。测试已保存连接时只传 `id`，确认后才发起网络请求。密钥在设置表单输入。 |
| `model.list, model.default, model.prefs` | 列出已保存的连接和当前选择。用 `model.default` 的 `profile_id` 切换到指定连接。写作偏好用 `model.prefs`。也可用 `model.delete {id}` 确认删除已存连接。 |
| `collector.settings, collector.save` | 读取采集范围和计划时间，或用 `projects, enabled, time` 更新。用户需明确提供新目录，核对完整范围和定时开关后再确认。 |
| `collector.list, collector.source` | 列出指定日的候选记录，按候选 `id` 或正式 `entry_id` 读取来源。 |
| `collector.update, collector.confirm, collector.ignore` | 用候选 `id` 确定目标。更新及确认可指定 `title, detail, plan_id, day`。确认时可改传 `task_id` 将任务加入工作日期所在周的计划，也可用 `is_key` 标记生成的进展。 |
| `collector.run` | 可传 `day`。扫描范围取自用户已配置的项目目录。执行前在操作卡上核对项目及可能使用的模型。 |

连接密钥、文件选择、下载和剪贴板通过应用提供的控件办理。

## 模型与写作偏好

通过 `state.settings.profiles` 读取已保存的连接，`state.settings.chat_profile` 是当前连接 ID。助手自动选用首个连接，已有有效选择时沿用该连接。连接列表为空时，当前连接 ID 为空字符串。连接的公开字段包括 `id, name, provider, base_url, model, has_key`。密钥由用户在模型连接表单填写。聊天或助手报告请求中的 `profile_id` 仅在本次请求生效。已有连接时，显式传入空字符串或失效 ID 会返回 HTTP 400。

| HTTP 动作 | 请求字段 | 返回与行为 |
| --- | --- | --- |
| `model.list` | `{}` | 返回 JSON 对象。字段 `profiles` 列出各模型连接的公开信息，`chat_profile` 为当前连接 ID。尚无连接时返回 `{"profiles":[],"chat_profile":""}`。在助手对话中执行同名动作会得到可读的模型列表。 |
| `model.save` | 新建用 `base_url, model`，可选 `name, provider, api_key`。编辑用 `id`。`clear_key:true` 表示移除密钥。 | `profile` 含公开字段。使用原服务地址且留空密钥，可沿用已保存的密钥。 |
| `model.test` | 新连接同 `model.save`，或使用已有 `id` | 实际请求所选服务，返回 `ok, message`。 |
| `model.default` | `profile_id` 为已保存的连接 ID。 | `ok, profile_id`。后续对话及月报、年报的生成默认采用该选择。 |
| `model.prefs` | `preferences`，最长 3000 字符。空字符串恢复默认 | `ok`。只影响措辞。 |
| `model.delete` | `id` | `ok`。删除当前连接后自动选用剩余连接。删去最后一个连接后，助手消息返回模型配置入口。 |
| `model.trial` | `message`，可选模型配置与日期 | 使用指定连接或当前模型在固定样例上下文中生成预览。尚无连接时提示配置模型。 |

## Codex 采集接口

当前版本默认隐藏采集导航。后台采用已配置的本机项目范围与北京时间。候选与已确认进展分开保存。用户申请查询真实操作资料时才调取对应来源。汇总报告通常只需已确认记录。

| HTTP 动作 | 请求字段 | 返回与行为 |
| --- | --- | --- |
| `collector.settings` | `{}` | 项目目录、是否启用、计划时间、时区和最近运行信息。 |
| `collector.save` | 可选 `projects, time, enabled`。项目为存在的本机绝对目录清单，时间为 `HH:MM`。 | 返回更新的设置。启用定时起草前要有项目目录。 |
| `collector.run` | 可选 `day` | 对该日及已配置目录起草，返回 `day, added, total, message`。重复采集会识别已处理回合。 |
| `collector.list` | 可选 `day` | `items`，包含候选 ID、标题、详情、日期、所属计划任务、状态及来源标识。可按 `pending, confirmed, ignored` 区分。 |
| `collector.source` | 候选 `id` 或正式 `entry_id` | `day, project, session_id, native_turn_id, raw`，供本机核对。 |
| `collector.update` | 候选 `id`。可选 `day, title, detail, plan_id, attachments` | 更新待处理的候选，返回 `id, entry_id`。 |
| `collector.confirm` | 候选 `id`，支持与更新相同的字段，可传 `is_key` 标记生成的进展 | 确认时可传 `task_id` 自动匹配或加入工作日期所在周的计划，也可使用候选已有的 `plan_id`，生成实际进展，返回 `id, entry_id`。重复确认会返回原进展 ID。 |
| `collector.ignore` | 待处理候选 `id` | 标记忽略，返回候选 ID。 |

## 界面操作

| 入口 | 可完成的操作 |
| --- | --- |
| 本周总览 | 切换周后，点「本周计划」右上角的「添加任务」，可逐级选择进行中的任务或子任务，也可新建并加入所选周。展开计划可查看详情。每日进展卡只读，可查看任务时间线或下载附件。 |
| 任务库、任务详情 | 在任务库选择任务即可查看详情。搜索任务名或子任务，按类型、状态和计划所属年月周筛选。列表展示直接加入相应周计划的任务及其上级路径，结果数量只统计直接匹配的任务。创建任务、添加子任务、编辑、改状态。时间线按实际工作日期展示所选时段内的已确认进展，进展正文默认折叠，点击标题可展开正文和附件。父任务的时间线在标题旁标明「本任务」或来源子任务的路径。点击「仅看关键进展」可筛选关键节点。支持按工作日或子任务筛选、查看附件及修订原进展。 |
| 周计划（已有直达链接） | 列表默认显示一级任务，点击箭头可展开直属子任务。点击任务行的「新增进展」可就地填写并保存进展。 |
| 工作报告 | 在日历中选择日、周、月或年。「报告正文」可阅读、复制或导出 Markdown。「关联任务」仅列出任务名称，点击名称可进入对应的任务时间线。 |
| 工作助手 | 在输入区切换已配置的模型，编辑来自任务或进展的预填请求，选择或粘贴附件，预览并确认写入。先完成上传再关联正式进展。 |
| 设置 | 在模型连接表单管理连接及密钥、测试连接。在助手提示词页调整写作偏好。 |
