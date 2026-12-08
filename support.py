"""Deterministic intake only. Eligibility and fulfillment always remain manual."""

import json
import re
import sqlite3
import time
from contextlib import contextmanager

SOUL_POLICY = (
    "大型节日活动（比如持续7-8天）期间充值888元以上，可以申请一次这个活动期间的魂石置换，充值券也适用。\n"
    "30个以上起换，超过200个可一换多。SR魂石目前只能剑姬、绯、夜枭这三个英雄的魂石互换。\n"
    "先提交申请，符合条件后人工会回复你，收到回复后再上线，实际置换时必须保持账号在线~"
)
THANKS = re.compile(r"^(谢谢(?:你|了|啦|哈|老板|大佬|客服)?|多谢|感谢|好的?|好嘞|嗯嗯?|收到|明白了?|知道了?|ok|okk|👌|👍|🙏)[!！。~～\s]*$", re.I)
ID_PATTERN = re.compile(r"(?:游戏\s*id|角色\s*id|id|原角色\s*id|旧角色\s*id)\s*[:：是为]?\s*(\d{6,12})(?!\d)", re.I)
SERVER_PATTERN = re.compile(r"(?:原区服|旧区服|区服|服务器)\s*[:：是为]?\s*(\d{1,5})|(?<!\d)(\d{1,5})\s*(?:区|服)")


def classify(text):
    lower = text.lower()
    if "自选神器" in text and "精魄" in text:
        return "unsupported"
    if re.search(r"(?:你是|是不是|是|是否).{0,5}(?:ai|机器人|自动回复)", lower):
        return "identity"
    topics = []
    if re.search(r"v\s*9|vip\s*9|vip福利|vip礼包", lower):
        topics.append("v9")
    if any(word in text for word in ("魂石", "灵魂石")):
        topics.append("soul")
    if any(word in text for word in ("补偿", "旧账号", "老账号", "账号清理", "角色清理")):
        topics.append("compensation")
    return "multiple" if len(topics) > 1 else (topics[0] if topics else None)


class Intake:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cases (
                    id INTEGER PRIMARY KEY, sender TEXT NOT NULL, topic TEXT NOT NULL,
                    fields TEXT NOT NULL, last_prompt TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending', updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS messages (
                    sender TEXT NOT NULL, message_id TEXT NOT NULL, case_id INTEGER,
                    text TEXT NOT NULL, attachments TEXT NOT NULL, reply TEXT,
                    delivery TEXT NOT NULL DEFAULT 'none', created REAL NOT NULL,
                    PRIMARY KEY(sender,message_id));
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def process(self, sender, message_id, text, attachments):
        text = (text or "").strip()[:4000]
        if not sender or not message_id:
            return None
        if not attachments and THANKS.fullmatch(text):
            return None
        if not text and not attachments:
            return None
        topic = classify(text)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM messages WHERE sender=? AND message_id=?",
                          (sender, message_id)).fetchone():
                return None
            case = db.execute("SELECT * FROM cases WHERE sender=? AND status!='done' ORDER BY id DESC LIMIT 1",
                              (sender,)).fetchone()
            previous_topic = case["topic"] if case else None
            if not case or (topic and topic != previous_topic and topic != "identity"):
                actual_topic = topic or "other"
                carried = {}
                if case and previous_topic == "other":
                    carried = {key: value for key, value in json.loads(case["fields"]).items()
                               if key in ("role_id", "server")}
                    db.execute("UPDATE cases SET status='done' WHERE id=?", (case["id"],))
                cursor = db.execute("INSERT INTO cases(sender,topic,fields,updated) VALUES(?,?,?,?)",
                                    (sender, actual_topic, json.dumps(carried), time.time()))
                case = db.execute("SELECT * FROM cases WHERE id=?", (cursor.lastrowid,)).fetchone()
            topic = case["topic"] if topic != "identity" else "identity"
            fields = json.loads(case["fields"])
            before = dict(fields)
            role_ids = ID_PATTERN.findall(text)
            if role_ids:
                if fields.get("role_id") and fields["role_id"] != role_ids[0]:
                    fields["conflict"] = True
                else:
                    fields["role_id"] = role_ids[0]
            elif re.fullmatch(r"\d{6,12}", text) and not fields.get("role_id"):
                fields["role_id"] = text
            server = SERVER_PATTERN.search(text)
            if server:
                new_server = next(value for value in server.groups() if value)
                if fields.get("server") and fields["server"] != new_server:
                    fields["conflict"] = True
                else:
                    fields["server"] = new_server
            if attachments:
                fields["has_attachment"] = True
            if "换" in text and re.search(r"\d+\s*(?:个|颗|枚)", text):
                fields["has_exchange_request"] = True

            first = not case["last_prompt"]
            reply = None
            if topic == "identity":
                reply = "这是自动客服，能按规则答复和收集材料，复杂问题由人工处理。"
            elif case["status"] in ("paused", "send_failed"):
                reply = None
            elif fields.get("conflict"):
                reply = "前后提供的角色或区服信息不一致，需要人工核实，先别重复提交。"
                db.execute("UPDATE cases SET status='paused' WHERE id=?", (case["id"],))
            elif topic == "unsupported":
                reply = "不支持这种置换。" if first else None
            elif topic == "multiple":
                reply = "这条涉及多个申请，先由人工核实，别重复提交。" if first else None
            elif topic in ("v9", "soul", "compensation"):
                missing = []
                if not fields.get("role_id"):
                    missing.append("原角色id" if topic == "compensation" else "游戏id")
                if topic in ("soul", "compensation") and not fields.get("server"):
                    missing.append("原区服" if topic == "compensation" else "区服")
                if topic == "soul" and not fields.get("has_exchange_request"):
                    missing.append("需求（用什么换什么、各多少个）")
                if not fields.get("has_attachment"):
                    missing.append({"v9": "V9截图（左上角VIP标识要清楚）",
                                    "soul": "充值档位截图",
                                    "compensation": "充值记录截图和最新区服新角色的完整个人主页截图"}[topic])
                prompt = "、".join(missing) + "发我下。" if missing else "材料已记录，资格和截图内容需要人工核实，暂未发放或置换。"
                prefix = ""
                if first:
                    prefix = {"v9": "首次达到V9可以申请礼包，领取前需要核实并查重。\n",
                              "soul": SOUL_POLICY + "\n",
                              "compensation": "旧账号清理后的充值券补偿政策长期有效。充值记录找不全的话先发一笔截图，新角色主页点游戏头像就能看到。\n"}[topic]
                # A new image does not prove its contents; never auto-approve it.
                if first or (fields != before and prompt != case["last_prompt"]):
                    reply = prefix + prompt
                db.execute("UPDATE cases SET last_prompt=? WHERE id=?", (prompt, case["id"]))
            elif first:
                missing = []
                if not fields.get("role_id"):
                    missing.append("游戏id")
                if not fields.get("server"):
                    missing.append("区服")
                reply = ("、".join(missing) + "和具体问题发我下，相关截图一起发下。" if missing
                         else "具体问题和相关截图发我下，复杂问题需要人工核实。")

            if topic not in ("v9", "soul", "compensation") and reply:
                db.execute("UPDATE cases SET last_prompt=? WHERE id=?", (reply, case["id"]))
            db.execute("UPDATE cases SET fields=?,updated=? WHERE id=?",
                       (json.dumps(fields), time.time(), case["id"]))
            db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?)",
                       (sender, message_id, case["id"], text, json.dumps(attachments), reply,
                        "planned" if reply else "none", time.time()))
            return reply

    def delivery(self, sender, message_id, successful):
        with self.connect() as db:
            db.execute("UPDATE messages SET delivery=? WHERE sender=? AND message_id=?",
                       ("sent" if successful else "uncertain", sender, message_id))
            if not successful:
                db.execute("UPDATE cases SET status='send_failed' WHERE id=(SELECT case_id FROM messages WHERE sender=? AND message_id=?)",
                           (sender, message_id))

    def cases(self):
        with self.connect() as db:
            result = []
            for row in db.execute("SELECT * FROM cases WHERE status!='done' ORDER BY updated DESC LIMIT 100"):
                item = dict(row)
                item["fields"] = json.loads(item["fields"])
                item["messages"] = [dict(message) for message in db.execute(
                    "SELECT text,attachments,reply,delivery,created FROM messages WHERE case_id=? ORDER BY created DESC LIMIT 30", (row["id"],))]
                result.append(item)
            return result

    def mark(self, case_id, status):
        if status not in ("paused", "done"):
            raise ValueError("Invalid status")
        with self.connect() as db:
            db.execute("UPDATE cases SET status=?,updated=? WHERE id=?", (status, time.time(), case_id))
