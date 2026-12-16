#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多通道签到结果推送（GitHub Actions 用）。

设计动机：workflow 文件更新需要 token 具备 workflow scope，很难自动化；
把推送逻辑放在普通脚本里，workflow 只留一行 `python notify.py`，
以后增删通道只改本文件，经 Contents API 即可更新，不再碰 workflow。

四通道自适应——配了哪个 Secret 就走哪个通道，可同时配多个：
  FEISHU_WEBHOOK      飞书群机器人（交互卡片）
  WECOM_WEBHOOK       企业微信群机器人（markdown 消息）
  SERVERCHAN_SENDKEY  Server酱（推到个人微信，免费版 5 条/天，本任务一天 2 条够用）
  WXTEST_APPID + WXTEST_SECRET + WXTEST_OPENID + WXTEST_TEMPLATE_ID
                      微信公众平台测试号（推到个人微信，免费无限制）

输入：汇总步骤写入 GITHUB_ENV 的 SIGNIN_OK / SIGNIN_RESULT / REPORT /
      TOTAL_CREDITS / STREAK_DAYS / CREDIT，以及 RUN_* 事件上下文。
输出：永远 exit 0（推送失败只发 ::warning::，不把成功的签到染红）。
"""

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone


def warn(message):
    print("::warning::%s" % message)


def main():
    ok = os.environ.get("SIGNIN_OK") == "true"
    result = os.environ.get("SIGNIN_RESULT", "UNKNOWN")
    report = os.environ.get("REPORT", "")
    credit = os.environ.get("CREDIT", "").strip()
    total = os.environ.get("TOTAL_CREDITS", "").strip()
    streak = os.environ.get("STREAK_DAYS", "").strip()
    event = os.environ.get("EVENT_NAME", "")
    cron = os.environ.get("SCHEDULE_CRON", "").strip()
    run_id = os.environ.get("RUN_ID", "")

    # ---------- 排程：计划班次 vs 实际执行，GitHub 排队延迟一目了然 ----------
    # delay_mins 供卡片高亮用：延迟超过 12 小时说明队列积压严重（近况常态）
    CRON_BJ = {"43 21 * * *": "05:43", "43 4 * * *": "12:43"}
    SHIFT_NAME = {"43 21 * * *": "早班", "43 4 * * *": "午班"}
    delay_mins = None
    shift_label = SHIFT_NAME.get(cron, "手动触发" if event != "schedule" else "未知班次")
    # 底部 note 用短版：只到几点或「手动触发」
    beat_short = "手动触发" if event != "schedule" else "计划班次 %s" % (CRON_BJ.get(cron, cron or "?"))
    beat = beat_short
    if event == "schedule" and cron in CRON_BJ:
        try:
            # 注意：github.run_started_at 在 Actions 上下文中不存在（那是 REST API 字段），
            # workflow 传来的 RUN_STARTED 恒为空——因此用 notify 自身运行时刻近似实际执行
            # 时刻（推送步骤在 job 末尾运行，误差仅几分钟，对小时级延迟显示无影响）
            bj = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=8)))
            hh, mm = map(int, CRON_BJ[cron].split(":"))
            cand = [(bj - timedelta(days=d)).replace(hour=hh, minute=mm, second=0, microsecond=0)
                    for d in (0, 1)]
            planned = max(c for c in cand if c <= bj)
            delay_mins = int((bj - planned).total_seconds() // 60)
            # 日期必须有：队列积压常超半天，没有日期「实际 05:39」看不出是哪天
            cross = "" if planned.date() == bj.date() else "跨日补跑 · "
            # 正文行用详细版（执行记录：计划 → 实际 + 延迟）
            beat = "执行记录：计划 %s %s → 实际 %s %s（%s延迟 %d 小时 %d 分）" % (
                planned.strftime("%m/%d"), CRON_BJ[cron],
                bj.strftime("%m/%d"), bj.strftime("%H:%M"),
                cross, delay_mins // 60, delay_mins % 60)
        except Exception:                                   # noqa: BLE001
            pass

    # 前缀：正常 🕐；延迟 > 12h 用 ⚠️ 提示队列积压
    beat_prefix = "⚠️" if (delay_mins is not None and delay_mins > 720) else "🕐"

    RESULT_SHORT = {
        "CLAIMED": "已领取", "ALREADY": "已签过·幂等跳过",
        "SUCCESS": "成功", "GROWTH": "成长完成", "ERROR": "执行出错",
    }
    # 卡片三档分级（v3）：
    #   绿卡 claim   —— 云端实际领取，完整统计栏 + 明细，唯一值得细看的卡
    #   蓝卡 inspect —— 幂等巡检，瘦身版（两行字），扫一眼即弃
    #   红卡 error   —— 执行异常，自带「怎么处理」指引，收到就知道第一步做什么
    if not ok:
        tier = "error"
        header_tpl = "red"
        title = "❌ WorkBuddy 签到异常 · 今日未入账"
    elif result in ("CLAIMED", "SUCCESS", "GROWTH"):
        tier = "claim"
        header_tpl = "green"
        title = ("✅ WorkBuddy 签到入账 · +%s" % credit
                 if (result == "CLAIMED" and credit) else "✅ WorkBuddy 签到正常")
    else:
        tier = "inspect"
        header_tpl = "blue"
        title = "🔎 WorkBuddy 签到巡检 · 无新入账"
    title = "%s · %s" % (title, shift_label)
    if ok:
        sign = ("领取 + %s 积分" % credit) if (result == "CLAIMED" and credit) else "已签过 ✓"
    else:
        sign = result
    repo_env = os.environ.get("GITHUB_REPOSITORY", "")
    run_id_env = os.environ.get("GITHUB_RUN_ID") or run_id
    run_url = ("https://github.com/%s/actions/runs/%s" % (repo_env, run_id_env)
               if repo_env and run_id_env else "")
    note = "🕐 %s ｜ 云端兜底 ｜ 状态 %s · %s ｜ run %s" % (
        beat_short, result, RESULT_SHORT.get(result, "未知"), run_id)
    note_md = note + (" · [查看日志 ↗](%s)" % run_url if run_url else "")
    # 卡片正文独立计划班次行（详细版：双日期 + 延迟）
    beat_line = "%s %s" % (beat_prefix, beat)

    # ---------- 统计三行（markdown 通道共用） ----------
    def stat_lines(color=True):
        def paint(txt, c):
            return '<font color="%s">%s</font>' % (c, txt) if color else txt
        return "\n".join([
            "今日签到：**%s**" % paint(sign, "info" if ok else "warning"),
            "累积获得：**%s**" % (total or "—"),
            "连续签到：**%s 天**" % (streak or "—"),
        ])

    sent = 0

    # ================= 通道 1：飞书（交互卡片） =================
    feishu_hook = os.environ.get("FEISHU_WEBHOOK", "").strip()
    if feishu_hook:
        try:
            def col(text):
                return {"tag": "column", "width": "weighted", "weight": 1,
                        "elements": [{"tag": "div",
                                      "text": {"tag": "lark_md", "content": text}}]}

            if tier == "inspect":
                # 蓝卡瘦身版：去掉三格统计栏，一行带过保底信息
                elements = [
                    {"tag": "div", "text": {"tag": "lark_md", "content":
                        "今日已签过 ✓ ｜ 累积获得 **%s** ｜ 连续签到 **%s 天**" % (total or "—", streak or "—")}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": beat_line}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": note_md}},
                ]
            elif tier == "error":
                # 红卡：单格状态 + 明细 +「怎么处理」三行指引
                stat = {"tag": "column_set", "flex_mode": "bisect",
                        "background_style": "grey", "horizontal_spacing": "default",
                        "columns": [col("今日签到\n**%s · %s**" % (
                            result, RESULT_SHORT.get(result, "未知")))]}
                fix_text = ("**怎么处理（按顺序判断）**\n"
                            "电脑开着：对 WorkBuddy 说「**凭据续期**」，下一班自动恢复\n"
                            "电脑关机中：忽略这张卡，明早本机 09:30 签上并自动续期\n"
                            "连续两天红卡：说「签到 doctor」做全链路体检")
                elements = [
                    stat,
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": report}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": fix_text}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": note_md}},
                ]
            else:
                # 绿卡：完整三格统计栏 + 明细
                stat = {
                    "tag": "column_set", "flex_mode": "trisect",
                    "background_style": "grey", "horizontal_spacing": "default",
                    "columns": [
                        col("今日签到\n**%s**" % sign),
                        col("累积获得\n**%s**" % (total or "—")),
                        col(("连续签到\n**%s 天**" % streak) if (ok and streak) else "连续签到\n**—**"),
                    ],
                }
                elements = [
                    stat,
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": beat_line}},
                    {"tag": "div", "text": {"tag": "lark_md", "content": report}},
                    {"tag": "hr"},
                    {"tag": "div", "text": {"tag": "lark_md", "content": note_md}},
                ]
            payload = {
                "msg_type": "interactive",
                "card": {
                    "config": {"wide_screen_mode": True},
                    "header": {
                        "template": header_tpl,
                        "title": {"tag": "plain_text", "content": title},
                    },
                    "elements": elements,
                },
            }
            req = urllib.request.Request(
                feishu_hook, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                print("feishu http", resp.status)
                sent += 1
        except Exception as exc:                            # noqa: BLE001
            warn("飞书推送失败：%s" % exc)

    # ================= 通道 2：企业微信群机器人（markdown） =================
    wecom_hook = os.environ.get("WECOM_WEBHOOK", "").strip()
    if wecom_hook:
        try:
            md = "%s\n%s\n> %s\n%s\n%s" % (title, stat_lines(), report.replace("\n", " "), beat_line, note)
            payload = {"msgtype": "markdown", "markdown": {"content": md}}
            req = urllib.request.Request(
                wecom_hook, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
                print("wecom http", resp.status, body.get("errmsg", ""))
                sent += 1
        except Exception as exc:                            # noqa: BLE001
            warn("企业微信推送失败：%s" % exc)

    # ================= 通道 3：Server酱（个人微信） =================
    sendkey = os.environ.get("SERVERCHAN_SENDKEY", "").strip()
    if sendkey:
        try:
            desp = "%s\n\n%s\n\n> %s\n\n%s\n%s" % (stat_lines(color=False), report, report, beat_line, note)
            data = urllib.parse.urlencode({"title": title, "desp": desp}).encode("utf-8")
            req = urllib.request.Request(
                "https://sctapi.ftqq.com/%s.send" % sendkey, data=data, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
                print("serverchan http", resp.status, body.get("message", ""))
                sent += 1
        except Exception as exc:                            # noqa: BLE001
            warn("Server酱推送失败：%s" % exc)

    # ================= 通道 4：微信测试号（个人微信，免费无限制） =================
    # 准备：公众平台测试号（mp.weixin.qq.com）扫码开通 → 拿 appID/appSecret
    #       → 个人微信扫码关注测试号拿 openid → 新增测试模板拿 template_id
    # 模板内容示例（字段名可自定义，与下面的 data key 对应即可）：
    #   结果：{{result.DATA}}
    #   积分：{{credit.DATA}}
    #   累积：{{total.DATA}}　连签：{{streak.DATA}} 天
    #   {{report.DATA}}
    #   {{beat.DATA}}
    wx_appid = os.environ.get("WXTEST_APPID", "").strip()
    wx_secret = os.environ.get("WXTEST_SECRET", "").strip()
    wx_openid = os.environ.get("WXTEST_OPENID", "").strip()
    wx_tpl = os.environ.get("WXTEST_TEMPLATE_ID", "").strip()
    if wx_appid:
        if wx_secret and wx_openid and wx_tpl:
            try:
                tok_url = ("https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential"
                           "&appid=%s&secret=%s" % (wx_appid, wx_secret))
                with urllib.request.urlopen(tok_url, timeout=20) as resp:
                    tok = json.loads(resp.read().decode("utf-8", "replace"))
                if tok.get("access_token"):
                    payload = {
                        "touser": wx_openid,
                        "template_id": wx_tpl,
                        "data": {
                            "result": {"value": ("%s（%s）" % (sign, RESULT_SHORT.get(result, "")))[:40]},
                            "credit": {"value": (credit or "—")[:40]},
                            "total": {"value": ("%s　连签 %s 天" % (total or "—", streak or "—"))[:40]},
                            "report": {"value": report[:100]},
                            "beat": {"value": beat_line[:60]},
                        },
                    }
                    req = urllib.request.Request(
                        "https://api.weixin.qq.com/cgi-bin/message/template/send?access_token=%s"
                        % tok["access_token"],
                        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        body = json.loads(resp.read().decode("utf-8", "replace"))
                        print("wxtest http", resp.status,
                              "errcode", body.get("errcode"), body.get("errmsg", ""))
                        sent += 1
                else:
                    warn("微信测试号 access_token 获取失败：%s" % tok.get("errmsg", tok))
            except Exception as exc:                        # noqa: BLE001
                warn("微信测试号推送异常：%s" % exc)
        else:
            warn("WXTEST_APPID 已配置，但缺少 WXTEST_SECRET / WXTEST_OPENID / "
                 "WXTEST_TEMPLATE_ID 之一，跳过测试号推送")

    if sent == 0 and not any(os.environ.get(k, "").strip() for k in (
            "FEISHU_WEBHOOK", "WECOM_WEBHOOK", "SERVERCHAN_SENDKEY", "WXTEST_APPID")):
        print("未配置任何推送通道 Secret，跳过推送（可选：FEISHU_WEBHOOK / "
              "WECOM_WEBHOOK / SERVERCHAN_SENDKEY / WXTEST_*）")
    else:
        print("推送完成，成功通道数：%d" % sent)
    return 0


if __name__ == "__main__":
    sys_exit = main()
    raise SystemExit(sys_exit)
