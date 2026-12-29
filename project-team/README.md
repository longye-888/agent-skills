# Project Team

正式版 [1.12.1](https://github.com/longye-888/agent-skills/releases/tag/1.12.1) · [MIT](LICENSE)

对 Codex 说「用 $project-team 帮我安排这个项目的分工，先给预览」。先看能否单人完成，再决定是否启用交接。当前版本支持负责人触发的交稿和独立复核。每次尝试有单独凭证，草稿进入 SQLite，项目文件只在负责人明确集成时改动。

## 安装与退出

在 Windows PowerShell 使用 Python 3.11 和 Git。可直接指定本目录的 SKILL.md，或经同意将整个 project-team 文件夹复制到目标项目的 .agents/skills/ 下，在新会话确认识别。下列命令从本 Skill 目录执行。路径含空格时保留引号。

```powershell
$repo = 'D:\example'
$env:PYTHONUTF8 = '1'
$OutputEncoding = [Text.UTF8Encoding]::new($false)
function Invoke-Team { python -B scripts/team.py -C $repo @args }
Invoke-Team preview
```

使用有初始提交、工作树干净的独立克隆。首次 init 将当前线程永久绑定为本库负责人。操作前核对线程和目录。install 在本克隆 .git/hooks 添加 pre-commit 和 pre-push，期间所有普通提交和推送都会受限。遇到现有同名钩子或自定义路径停止，改用独立克隆。不要自动信任宿主钩子。

```powershell
Invoke-Team init
Invoke-Team install
Invoke-Team doctor
```

doctor 的 managed 只代表脚本已放置，先用一次性克隆验证未授权提交被拒和合规提交通过。uninstall 删除内容仍匹配的两枚钩子，保留工作树和 .git/project-team.sqlite3。升级前暂停任务、核对草稿、用旧版本卸载钩子，备份静止状态库和旧版目录后更换，再安装并验证。中断后检查 doctor，原路径原版本重复 install 或 uninstall。若钩子内容不符先人工比对。移除 Skill 时只移除自己安装且未改动的副本。保留状态库直到确认不再需要历史。

## 定向核验

在普通交稿模式下，若宿主提供稳定的定向消息路径和可核验的回信来源，却不直接返回线程 ID，使用以下方法代替 bind。每个角色分别进行，包括审查者。

1. 负责人执行 `Invoke-Team invite dev '计价实现'`。仅向选中的子会话定向发送角色和 challenge，不能广播。
2. 该子会话自己执行 `Invoke-Team identify dev $challenge`，把返回的 proof 和 thread 通过原宿主路径回复给负责人。不要公开凭证。
3. 负责人核实回复确实来自目标路径，执行 `Invoke-Team confirm dev $proof`。核对返回的 thread 与回执一致后再分派。脚本从登记进程读取身份，不从聊天文本导入 ID。

邀请和回执限十分钟且只能用一次。超时、投错或回执丢失时重新 invite，旧邀请立即失效。邀请未完成时禁止向相关任务签发授权。替换人员须先暂停相关工作。该流程依赖宿主定向通信和协作方遵守规则，不能抵抗同账号主动伪造环境。无法辨认回信来源时只交换文本。

## 从派发到验收

能取得宿主线程 ID 时，用各自 doctor 的 thread 核对。若已通过定向核验，跳过下方两条 bind。以下示例假定仓库有 price.py 和 test.py，命令中的变量按实际结果填写。所有人都使用上面的 Invoke-Team 定义。

```powershell
Invoke-Team bind dev $devThread '计价实现'
Invoke-Team bind qa $reviewThread '独立复核'
Invoke-Team task A dev qa price.py '实现 total(cents,count)' '返回整数分，负数抛 ValueError' --read test.py
Invoke-Team grant A --seconds 1800
Invoke-Team status
```

按 SKILL.md 发任务单，只传 attempt 和必要材料。可重复 --read 或 --depends 任务编号。验收文件只列在读集。执行者在自己的会话运行下列命令，令 $body 为已自测的完整文件文本。PowerShell 管道会补末尾换行，先去掉多余末尾换行。

```powershell
$t = Invoke-Team show A | ConvertFrom-Json
$ticket = Invoke-Team claim A $t.attempt | ConvertFrom-Json
$body.TrimEnd([char[]]"`r`n") | python -B scripts/team.py -C $repo draft A $t.attempt $ticket.token
if ($LASTEXITCODE) { throw '草稿保存失败，请核对状态' }
Invoke-Team show A
Invoke-Team submit A $t.attempt $ticket.token '填写实际自测输入、命令与结果'
```

审查者读取 show，核对实际文本、测试和预先固定的判据。失败用 fail 并写明反例，负责人重新 grant。通过时使用 pass。

```powershell
$t = Invoke-Team show A | ConvertFrom-Json
Invoke-Team review A $t.attempt pass '填写独立复现证据'
```

负责人获准后执行 integrate，将审查通过的版本写入工作树，逐步检查每条命令结果，有错误就停止。按项目规定运行类型检查和测试。只提交对应文件。

```powershell
Invoke-Team integrate A
git -C $repo diff -- price.py
python -B "$repo/test.py"
git -C $repo add -- price.py
git -C $repo commit -m 'Implement total'
Invoke-Team accept A (git -C $repo rev-parse HEAD) '填写实际集成结果'
```

- status 查看任务和交稿有效期（Unix 秒），show A 查看当前稿和历次记录。pause A 原因 后核对草稿再 grant。revoke A 原因 后必须显式 restart A 原因 再 grant。cancel A 原因 永久结束。已领取但凭证丢失时暂停后重发，不从日志恢复密钥。
- 基线相关变化时 pause，核对差异，retry A 原因 采用新基线，再 grant 和复核。若判据或范围变化，取消后建新任务。无关提交可继续。暂停/撤销保留冲突占位，确认弃用后 cancel。
- 集成中断先查 status、Git 差异和 HEAD。已提交且检查匹配可重新测试再 accept。否则先暂停，手工保存并核对变动，恢复干净工作树后再接续。不自动清除现场。

## 边界

仅支持精确的已有 100644 UTF-8 文本文件，草稿上限 50 万字符。按 LF 交付，禁用路径别名、重解析点和硬链接。只处理标准独立克隆。任务读集决定版本检查范围，不能阻止模型看到其他材料。脚本不执行交稿代码，测试证据由各角色提供。凭证会作为本地进程参数，切勿贴到聊天或仓库。

同一系统账号可以改环境、数据库或绕过 Git 钩子。线程标识只防误操作。Git 钩子不能拦截任意文件写入。严格隔离需独立账号或沙箱并裁剪材料。

## 原生钩子与隔离源码副本

**仅限专用克隆。** 这是由负责人触发的受控交接。Codex 加载钩子后，除当前任务对应的领取、保存、预检、写副本和交卷命令，其他受支持工具调用都会被拒绝，包括负责人在该目录内的工具调用。负责人和审查者从克隆外操作，执行线程从克隆根目录操作。请勿在日常仓库安装。

作者在授权的独立环境完成设计和自测。每个尝试只能将冻结的完整 UTF-8 稿件写入一次 `.git/project-team-work/<尝试>/<目标文件>`。其余读集文件来自任务基线。作者没有修改原工作树、改判据、合并或发布的权限。工作树集成仍须独立复核通过。单个工作线程只使用这一份专用克隆，不共享私人材料。

### 负责人准备

1. 核对授权、可见材料及撤销方式。按前文初始化项目、安装 Git 钩子并验证允许和拒绝样本。用 `Invoke-Team native-install` 放置项目钩子。已有 hooks.json 时保留原样，另选克隆。不要提交生成的配置。安装后脚本变更必须重新审核。
2. 使用与执行线程相同的 Codex 版本和配置目录运行 `Invoke-Team native-check`。它通过 app-server 的 hooks/list 检查项目清单。由用户按 [官方文档](https://developers.openai.com/codex/hooks/) 核对项目和钩子信任，只在 installed 为 true 且 trust 为 trusted 时继续。不得跳过检查、关闭沙箱或信任其他钩子。宿主单独请求命令审批时，逐条核对，不能将预检通过视作宿主批准。
3. 在克隆根目录启动或恢复执行线程，使用宿主返回的稳定线程 ID 绑定。按普通流程建任务并 grant。原生模式任务编号限 1–64 个 ASCII 字母、数字、下划线或连字符，首字符只能是字母或数字。负责人向作者交付目标、判据、材料、脚本路径、任务号和尝试号。安装前已领取并保存本轮草稿的原线程可以直接进入预检。

### 执行线程交接

以下为命令格式。每次只执行一条，使用脚本的绝对路径和正斜杠，保留双引号。不要加前后缀或管道。正文与自测记录均为 UTF-8 的 URL 安全 Base64，保留末尾填充。可在作者的独立环境用 Python 的 `base64.urlsafe_b64encode(text.encode()).decode()` 生成。每个编码参数至多 24000 个字符，宿主可能有更低限制。过长改用前文的普通交稿模式。

```text
python -B "D:/example/project-team/scripts/team.py" claim A <尝试号>
python -B "D:/example/project-team/scripts/team.py" draft64 A <尝试号> <领取凭证> <正文编码>
```

1. 负责人执行 `Invoke-Team probe A`。作者按顺序分别执行返回的两条原始命令。正例应输出 positive，反例必须由 PreToolUse 拦截并显示「project-team 反例已拒绝」。只看到非零退出码、缺失回执或反例进入执行进程时停止。切勿手工调用 native-event。
2. 负责人核对真实回执、授权和期限，取正例命令末尾的随机值，运行 `Invoke-Team authorize A $nonce`。将返回的单次命令原样交给原执行线程。钩子与执行进程分别核对权限。预检最长有效 10 分钟，调用回执最长 30 秒，均受任务期限约束。若宿主不允许访问状态库，停止并保留草稿。
3. 核对写入返回的路径、摘要和实际副本。独立环境复现测试后，由作者在原线程交卷。脚本再次核对副本和读集。

```text
python -B "D:/example/project-team/scripts/team.py" submit64 A <尝试号> <领取凭证> <自测记录编码>
```

4. 审查者按 show 中的原稿、copy.attempt 及摘要复核实际副本。后续 review、integrate、accept 同前。未完成的尝试先 pause 或 revoke。负责人通过 `Invoke-Team native-uninstall` 移除本次生成且内容未变的钩子，用 native-check 核对清单，再按前文卸载 Git 钩子。旧线程可能缓存旧配置，应关闭或重新加载。卸载不会删除工作、草稿或证据。

status 中 source_grant 固定为 false，表示没有原工作树直接写权。copy_permit 仅表示进入副本授权阶段，最终写入还须通过实时检查。doctor 不替代 native-check 和当前会话的正反例。子会话的事件可能上报父会话 ID，进程还会核对自己的线程和工具调用 ID。同账号下主动伪造环境或数据库超出防护范围。命令历史可能包含本地路径、凭证及编码正文。Base64 不提供保密性。
