"""Adapt the work assistant's conversation and confirmation cards to office chat."""
import json
import re

import assistant_service
import domain
import journal_operations


_ACCEPT = re.compile(r"(?:确认(?:执行|保存|写入|全部|新增|修改)?|确定|是的?|好(?:的)?|可以)[。！!]?")
_CANCEL = re.compile(r"(?:取消(?:操作|执行)?|不确认|算了|不用了|不要了)[。！!]?")


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS office_bot_sessions (
        binding TEXT NOT NULL, session_id TEXT NOT NULL, last_message_id INTEGER NOT NULL,
        last_reply TEXT NOT NULL, history TEXT NOT NULL, pending TEXT NOT NULL,
        PRIMARY KEY(binding, session_id))""")


def _review(operation, number=None):
    title = operation["title"]
    if number is not None:
        title = f"{number}. {title}"
    return f"**{title}**\n\n{operation['summary_markdown']}"


def _operation_cards(db, result):
    if result.get("operation"):
        return [result["operation"]]
    change = result.get("status_change")
    if change:
        return [journal_operations.prepare(db, "task.status", {
            "id": change["task_id"], "status": change["status"]})["operation"]]
    cards = []
    for draft in result.get("drafts", []):
        params = {k: draft[k] for k in ("id", "day", "title", "detail", "plan_id", "is_key") if k in draft}
        cards.append(journal_operations.prepare(db, "entry.save", params)["operation"])
    return cards


def _format_response(db, result):
    reply = result["reply"]
    refs = result.get("references", [])[:20]
    drafts = result.get("drafts", [])
    unassigned = [journal_operations.markdown_text(d["title"]) for d in drafts if not d.get("plan_id")]
    if len(unassigned) == 1:
        return f"「{unassigned[0]}」是哪项任务的进展？", {}, refs
    if unassigned:
        items = "\n".join("- " + title for title in unassigned)
        return "请告诉我下面每条进展各自对应哪项任务。\n\n" + items, {}, refs
    if result.get("operation") or result.get("status_change") or drafts:
        cards = domain._transact(db, _operation_cards, result)
        reviews = [_review(card, i if len(cards) > 1 else None) for i, card in enumerate(cards, 1)]
        instruction = "回复 **确认** 执行，或回复 **取消**。"
        if len(cards) > 1:
            instruction = f"回复 **确认** 保存以上 {len(cards)} 条进展，或回复 **取消**。"
        return ("\n\n".join([*reviews, instruction]),
                {"tokens": [card["token"] for card in cards]}, refs)
    choices = result.get("choices", [])
    if choices:
        labels = [journal_operations.markdown_text(re.sub(r"^\d+\.\s*", "", c["label"])) for c in choices]
        lines = [f"{i}. {label}" for i, label in enumerate(labels, 1)]
        return ("\n\n".join([reply, "\n".join(lines), "回复对应的数字即可选择，或回复 **取消**。"]),
                {"choices": [c["message"] for c in choices]}, refs)
    return reply, {}, refs


def _finish(db, tokens):
    replies = [assistant_service.dispatch(db, "assistant.execute", {"token": token})["reply"] for token in tokens]
    return "\n\n".join(replies)


def _reply(db, text, history, pending):
    choice = text.strip()
    tokens = pending.get("tokens", [])
    if tokens and _ACCEPT.fullmatch(choice):
        # A multi-card preview contains only local progress writes. Commit all or none.
        # Single-card model checks and collection jobs can involve external I/O.
        reply = domain._transact(db, _finish, tokens) if len(tokens) > 1 else _finish(db, tokens)
        return reply, {}, []
    if pending and _CANCEL.fullmatch(choice):
        return "已取消这次操作。", {}, []
    choices = pending.get("choices", [])
    if choices and re.fullmatch(r"[0-9]{1,4}", choice):
        number = int(choice)
        if not 1 <= number <= len(choices):
            return f"请回复 1 到 {len(choices)} 之间的数字，或回复「取消」。", pending, []
        text = choices[number - 1]
    if not pending and (choice.rstrip("。！!") in ("确认", "确认执行", "确认保存") or _CANCEL.fullmatch(choice)):
        return "当前会话没有待确认的操作。", {}, []
    result = assistant_service.dispatch(db, "assistant.chat", {"message": text, "history": history})
    return _format_response(db, result)


def respond(db, binding, session_id, text, message_id):
    """Handle one inbox item outside a write transaction, in session FIFO order."""
    row = db.execute("""SELECT last_message_id,last_reply,history,pending FROM office_bot_sessions
                        WHERE binding=? AND session_id=?""", (binding, session_id)).fetchone()
    if row and row["last_message_id"] == message_id:
        return row["last_reply"]
    if row and row["last_message_id"] > message_id:
        raise ValueError("工作助手消息顺序有误。")
    pending = json.loads(row["pending"]) if row else {}
    history = json.loads(row["history"]) if row else []
    record_turn = True
    try:
        if not db.execute("SELECT chat_profile FROM assistant_prefs WHERE id=1").fetchone()[0]:
            reply, next_pending, references = "模型不可用，请先添加模型。", {}, []
        else:
            reply, next_pending, references = _reply(db, text, history, pending)
    except assistant_service.StructuredReplyError as error:
        # Cache the delivery receipt below without replacing the last usable conversation turn.
        reply, next_pending, record_turn = str(error), pending, False
        if pending.get("tokens"):
            reply += " 上一次的操作预览仍待确认。"
        elif pending.get("choices"):
            reply += " 上一次列出的选项仍然有效。"
    except ValueError as error:
        reply, next_pending, references = str(error), {}, []
    if record_turn:
        turn = {"role": "assistant", "content": reply[:1200]}
        if references:
            turn["references"] = references
        history = [*history[-8:], {"role": "user", "content": text[:1200]}, turn]
    with db:
        if pending != next_pending:
            # Text confirmations address the most recent card. Retire superseded
            # previews, keeping executed receipts available for idempotent retries.
            db.executemany("DELETE FROM assistant_operations WHERE token=? AND receipt IS NULL",
                           [(token,) for token in pending.get("tokens", [])])
        db.execute("""INSERT INTO office_bot_sessions(binding,session_id,last_message_id,last_reply,history,pending)
                      VALUES(?,?,?,?,?,?) ON CONFLICT(binding,session_id) DO UPDATE SET
                      last_message_id=excluded.last_message_id,last_reply=excluded.last_reply,
                      history=excluded.history,pending=excluded.pending""",
                   (binding, session_id, message_id, reply, json.dumps(history, ensure_ascii=False),
                    json.dumps(next_pending, ensure_ascii=False)))
    return reply
