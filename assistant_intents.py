"""Deterministic routing for journal commands and app help."""
import json
import re
from datetime import date, timedelta

from journal_operations import task_label

SCOPE_REPLY = "我可以帮你管理工作手记中的任务、周计划、进展、报告和设置。请告诉我要处理哪项工作。"
PAGES = {"本周总览": "home", "任务库": "tasks", "周计划": "plan", "工作报告": "reports",
         "周报": "week", "月报": "month", "年报": "year", "设置": "settings"}
HELP = "可以告诉我刚完成了什么，也可以直接说“查看本周计划”“打开周报”或“生成上个月的月报”。任务和记录的修改会先列出，确认后保存。"
WORK_STATEMENT = re.compile(r"^(?:(?:今天|今日|昨天|昨日|我|我们|刚刚|刚|已经|已)\s*)*(?:完成了?|做完了?|搞定了?|结束了?|交付了?)\s*(?:一[个项份次]\s*)?(?:任务\s*[：:]\s*)?(.+?)[。！!；;]*$")
TASK_FINISHED = re.compile(r"^(?:(?:今天|今日|昨天|昨日|我|我们|已经|已)\s*)*(?:把|将)?(.+?)(?:这[个项]|的)?任务(?:已经|已)?(?:完成|做完|搞定)了?[。！!]*$")
UNSPECIFIED = {"任务", "一个任务", "一项任务", "工作", "事情", "这项", "这个", "它", "了", "一个", "一项"}
FORM = re.compile(r"^请(?:为任务「.*?」记录进展，具体内容为|更新任务「.*?」，具体修改为|修改任务「.*?」在 .*? 的进展「.*?」。\n原内容：.*?\n修改为)[：:](.*)$", re.S)
WEEK_PLANS = re.compile(
    r"(?:请问|请帮我|帮我|请)?(?:查看|查询|看看|看一下|查一下|列出)?(?:我(?:们)?的?)?"
    r"(?:(?:本周|这周|本星期|这(?:个)?星期|[上下]一?周|[上下](?:个)?星期)(?:的)?(?:我(?:们)?的?)?"
    r"(?:都?有(?:哪些|什么|啥)|安排了(?:哪些|什么))?(?:工作)?(?:周?计划|安排|任务|目标)"
    r"|周计划)(?:都?有(?:哪些|什么)|是什么)?(?:呢|吗)?[？?。]?"
)


def clarify(reply):
    return {"intent": "clarify", "reply": reply}


def operation(action, **params):
    return {"intent": "operation", "action": action, "params": params}


def record_choice(label, **params):
    params.pop("attachments", None)
    return {"label": label, "message": "操作 work.record " + json.dumps(params, ensure_ascii=False)}


def command_text(message):
    match = re.fullmatch(r"操作\s+([a-z]+\.[a-z]+)(?:\s+(.+))?", message.strip(), re.S)
    if not match:
        return None
    try:
        params = json.loads(match[2] or "{}")
    except ValueError:
        return clarify("操作参数需要是 JSON 对象。")
    if not isinstance(params, dict):
        return clarify("操作参数需要是 JSON 对象。")
    return {"intent":"operation", "action":match[1], "params":params}


def form_content(message):
    match = FORM.fullmatch(message)
    return match[1].strip() if match else None


_CONTINUE = re.compile(r"(?:是的?|好(?:的|啊)?|嗯|对(?:的)?|可以|没错|确认|同意|继续(?:执行|操作)?|接着做)[。！!\s]*")


def requests_planned_subtask(message, history):
    """Recognize an explicit dependency to check a proposed write for completeness."""
    def mentions_both(text):
        return bool(re.search(r"子任务|下级任务|子项", text) and re.search(
            r"(?:加入|加到|排进|放入|列入|安排到|关联到?|纳入|放到|添加到).{0,12}(?:周|星期|礼拜).{0,5}计划", text)
            and not re.search(r"(?:不要|不用|暂不|不必|别)(?:把.{0,20})?(?:加入|加到|关联|安排|排进|放|列入|纳入)", text))

    if not _CONTINUE.fullmatch(message) or not isinstance(history, list):
        return mentions_both(message)
    # The last substantive user turn bounds the request. A previous, unrelated
    # conversation about subtasks must not change what a later confirmation means.
    for turn in reversed(history[-10:]):
        if not isinstance(turn, dict) or not isinstance(turn.get("content"), str):
            continue
        text = turn["content"].strip()
        if mentions_both(text):
            return True
        if turn.get("role") == "user" and not _CONTINUE.fullmatch(text):
            break
    return False


_ENTRY_REF = r"(?:(?:这|该|本|今天的)(?:一?[条项次])?(?:进展|记录)?(?:的)?|(?:此条|它)(?:的)?)?"
_KEY_LABEL = r"关键(?:进展(?:节点)?|节点|标记)"
_TAG_COMMAND = re.compile(
    r"(?:请|帮我|请帮我)?(?:并且|并)?(?:把|将)?"+_ENTRY_REF+
    r"(?:(?:(?:标记|标|设置|设|改)(?:成|为)|作为|是(?:一[个项条])?)(?P<label>"+_KEY_LABEL+r"|普通进展)|"
    r"(?P<remove>取消|去掉|移除)"+_ENTRY_REF+_KEY_LABEL+r"(?:标记|标签)?)"
)


def entry_tag_request(text):
    """Separate an explicit tag instruction from the work text it annotates."""
    text = text.strip()
    heading = re.fullmatch(r"(?:请|帮我)?(?:记录|添加|补录)?(?:一条)?关键进展(?:节点)?[：:]\s*(.*)", text, re.S)
    if heading:
        return True, heading[1].strip()
    # Match a whole clause so a task named “关键节点测试” remains ordinary text.
    clauses = re.split(r"([，,。；;\n]|(?=并(?:标记为|标为|设为)))", text.rstrip(" 。！!；;"))
    for i in (0, len(clauses)-1):
        match = _TAG_COMMAND.fullmatch(clauses[i].strip(" 。！!"))
        if match:
            rest = "".join(clauses[2:] if i == 0 else clauses[:-2]).strip(" ，,。；;\n")
            return not match["remove"] and match["label"] != "普通进展", rest
    return None, text


def clean_title(value):
    return value.strip().rstrip("。！!；;").strip(" ：:「」《》“”\"'")


def similar_title(left, right):
    def pairs(title):
        compact = re.sub(r"[\W_]", "", title.casefold())
        return {compact[i:i+2] for i in range(len(compact)-1)}
    a, b = pairs(left), pairs(right)
    common = len(a & b)
    return common >= 2 and 2*common >= 0.6*(len(a)+len(b))


def completed_work(message, ctx):
    first = re.split(r"[，,。；;\n]", message, maxsplit=1)[0].strip()
    if re.search(r"[？?]|是否|哪些|什么|多少|哪几|几个|了吗|有没有|还没|没有|没能|尚未", first):
        return None
    match = WORK_STATEMENT.fullmatch(first) or TASK_FINISHED.fullmatch(first)
    if not match:
        return None
    if not re.search(r"已|刚|了|做完|搞定", first):
        return None
    subject = clean_title(re.sub(r"(?:这[个项]|的)?(?:任务|工作)$", "", match[1]).strip())
    subject = clean_title(re.sub(r"^(?:名为|叫做)", "", subject))
    if not subject or subject in UNSPECIFIED or subject.startswith(("一个任务", "一项任务")):
        return clarify("完成的是哪项任务？请补充任务名称或具体成果。")
    named = [t for t in ctx["tasks"] if t["title"] == subject]
    if not named:
        named = [t for t in ctx["tasks"] if t["title"] in subject or subject in t["title"]]
    notes = [part.strip() for part in re.split(r"[，,。；;\n]+", message)[1:] if part.strip()]
    notes = [part for part in notes if not re.search(r"(?:系统|列表|库里).{0,6}(?:没有|不存在)|记下来|记一下|建个任务|帮我记录", part)]
    row = {"title": first, "detail": "，".join(notes), "day": ctx["day"]}
    if ctx.get("requested_key") is not None:
        row["is_key"] = ctx["requested_key"]
    if len(named)>1:
        tasks = {t["id"]: t for t in ctx["tasks"]}
        choices = [record_choice(f"{n}. {task_label(t['id'], tasks)}", task_id=t["id"], **row)
                   for n, t in enumerate(named, 1)]
        refs = [{"type":"task", "id":t["id"], "title":t["title"]} for t in named]
        return {**clarify("这条进展要记在哪项任务下？"), "choices":choices, "references":refs}
    if named:
        task = named[0]
        row["task_id"] = task["id"]
        row["complete_task"] = task["kind"] in {"short","long"} and task["title"] == subject
    else:
        possible = [t for t in ctx["tasks"] if similar_title(t["title"], subject)]
        if possible:
            choices = [record_choice("关联「"+t["title"]+"」", task_id=t["id"], **row) for t in possible]
            choices.append(record_choice("新建「"+subject+"」", task_title=subject, complete_task=True, **row))
            return {**clarify("任务库中有相近名称。这次进展属于已有任务，还是需要新建？"), "choices": choices}
        row.update(task_title=subject, complete_task=True)
    return operation("work.record", **row)


def add_to_week(message, ctx):
    if re.search(r"哪些|什么|怎么|如何|为什么|能否|是否|可以吗|不要|不想|取消|别把|不把|不能|[？?]|^(?:请)?(?:查看|查询|看看|列出)", message):
        return None
    match = re.fullmatch(r"(?:请帮我|帮我|请)?(?:把|将)?(.+?)(?:加入|加到|添加到|放入|列入)(?:(?:本周|这周|当周)(?:的周?)?|周)计划[。！!]?", message)
    if not match:
        return None
    subject = re.sub(r"[，,、 ]*(?:并且|并|然后|再)$", "", match[1]).strip()
    creating = re.fullmatch(r"(?:新建|创建|新增)(?:一[个项])?(?:任务[：:]?)?(.+?)(?:的任务)?", subject)
    name = clean_title(creating[1] if creating else subject)
    if not creating and name.startswith("任务「"):
        name = clean_title(name[2:])
    matches = [t for t in ctx["tasks"] if t["title"] == name]
    if not creating and name in ("这项任务", "这个任务", "当前任务") and ctx.get("task_id"):
        matches = [t for t in ctx["tasks"] if t["id"] == ctx["task_id"]]
    if len(matches) > 1:
        return clarify("有多个同名任务，请从对应的任务详情操作，或在周计划中按上级任务选择。")
    if matches:
        if matches[0]["status"] != "active":
            return clarify("只能将进行中的任务加入周计划，请选择一项进行中的任务。")
        return operation("plan.save", task_id=matches[0]["id"], week=ctx["day"])
    if not name or name in UNSPECIFIED or name in {"这项任务", "这个任务", "当前任务"}:
        return clarify("要把哪项任务加入周计划？请补充任务名称。")
    return operation("plan.save", new_task={"title": name}, week=ctx["day"])


def local_intent(message, ctx):
    """Recognize only deterministic shortcuts; defer other natural requests to the model."""
    attendance = re.fullmatch(
        r"(?:请帮我|帮我|请)?(?:把|将|我)?(?:今天|今日|昨天|昨日|前天|(?:上|本|这)周[一二三四五六日天]|\d{4}-\d{2}-\d{2})"
        r"(?:我)?(?:标记为|标为|算作)?(?:来)?(休息|加班)(?:了)?[。！!]?", message)
    if attendance:
        return operation("day.mark", day=ctx["day"], kind="rest" if attendance[1] == "休息" else "overtime")
    membership = add_to_week(message, ctx)
    if membership:
        return membership
    if re.fullmatch(r"(?:请|帮我)?(?:查看|看看|列出|查询)(?:所有|全部|当前任务的)?关键进展[。？?]?", message):
        params = {"task_id":ctx["task_id"]} if ctx.get("task_id") else {}
        return operation("entry.list", is_key=True, **params)
    if message in ("帮助","你能做什么","你能做什么？","怎么用工作助手","工作助手怎么用"):
        return {"intent":"help", "reply":HELP}
    if re.search(r"如何|怎么|怎样",message) and re.search(r"添加附件|上传附件|粘贴|导出|复制报告|(?:设置|配置|切换|选择)(?:助手)?模型",message):
        return {"intent":"help", "reply":usage_help(message)}
    for name,page in PAGES.items():
        if re.fullmatch(r"(?:请|帮我)?(?:打开|进入|前往|跳转到)"+name, message):
            return {"intent":"navigate","page":page}
    if re.fullmatch(r"(?:请|帮我)?(?:打开|进入|前往|跳转到)日报", message):
        return {"intent":"navigate","page":"week"}
    if re.search(r"(?:设置|配置|测试|修改|删除|新增).{0,6}(?:模型连接|API\s*Key|模型密钥|模型端点)",message,re.I):
        return {"intent":"navigate","page":"settings"}
    if re.fullmatch(r"(?:请|帮我)?(?:查看|列出|看看|查询)?(?:当前|现有|所有|全部|我的)?任务(?:列表|清单|库|有哪些)?[？?]?", message):
        return operation("task.list")
    if message in ("查看采集设置","查看采集项目","当前采集了哪些项目","采集设置"):
        return operation("collector.settings")
    if re.fullmatch(r"(?:查看|查询|列出|看看)?(?:已配置的|可用的)?模型(?:列表|有哪些)[？?]?", message):
        return operation("model.list")
    if WEEK_PLANS.fullmatch(message):
        return operation("plan.list", week=ctx["day"], **({"task_id":ctx["task_id"]} if ctx["task_id"] else {}))
    archive = re.fullmatch(r"(?:请|帮我)?(?:归档|保存快照)[：:\s]*(?:本周|本月|今年)?(周报|月报|年报)", message)
    if archive:
        return operation("report.archive", period=PAGES[archive[1]], day=ctx["day"])
    deadline = re.fullmatch(r"(?:请|帮我)?(?:把|将)?(.+?)(?:的)?截止(?:日期|日|时间)(?:改到|改为|设为|调整到)\s*(\d{4}-\d{2}-\d{2}|(?:本|这|下)?周[一二三四五六日天])[。]?",message)
    if deadline:
        name = clean_title(deadline[1])
        matches = [t for t in ctx["tasks"] if t["title"] in name]
        if len(matches) == 1:
            value = deadline[2]
            if "周" in value:
                base = date.fromisoformat(ctx["day"])
                weekday = "一二三四五六日".index(value[-1].replace("天","日"))
                value = (base + timedelta(days=weekday-base.weekday()+(7 if value.startswith("下") else 0))).isoformat()
            return operation("task.save", id=matches[0]["id"], due=value)
        return clarify("请提供一个可唯一识别的任务名称，或从任务详情选择「用 AI 编辑任务」。")
    titled = re.fullmatch(r"(?:请|帮我|请帮我)?(?:新建|新增|创建|添加|建)(?:一[个项]|个)(.{1,120}?)的任务[。]?",message)
    if titled:
        return operation("task.save", title=clean_title(titled[1]))
    create = re.fullmatch(r"(?:请|帮我|请帮我)?(?:新建|新增|创建|添加)(?:一[个项])?(短期|长期|常设|周期)?任务\s*[：:]?\s*(.*?)[。]?", message)
    if create:
        title = clean_title(re.sub(r"^(?:名为|叫做|叫)", "", create[2]))
        if not title:
            return clarify("新任务叫什么名字？")
        if re.search(r"[，,；;\n]|截止|上级|子任务|每周|每隔", title):
            return None
        kinds = {"短期":"short", "长期":"long", "常设":"ongoing", "周期":"recurring"}
        return operation("task.save",title=title,kind=kinds.get(create[1],"short"))
    return None


def usage_help(message):
    if "附件" in message or "上传" in message:
        return "点击工作助手输入框左下角的「＋」添加附件，也可以直接粘贴文件或图片。发送后即可归档。"
    if any(word in message for word in ("导出","复制","下载")):
        return "打开「工作报告」，在日历里选一个月或一年。生成报告后，在「报告正文」里可以复制或导出 Markdown。"
    if "模型" in message:
        return "在工作助手输入框下方选择模型，下一条消息就会使用新选择。需要添加或测试模型连接时，打开「设置」。"
    if "设置" in message:
        return "在「设置」中管理模型连接、写作偏好和采集项目。"
    return "你想查一件事，还是记一笔进展？可以直接说“这周有哪些安排”或“今天核对完了月报”。"
