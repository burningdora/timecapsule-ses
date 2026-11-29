#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TimeCapsule -> Amazon SES: напоминания о капсулах.

Индивидуальная работа, вариант A (базовый уровень), сервис Amazon SES.

Скрипт берёт капсулы из JSON-файла (по умолчанию) или из RDS (--source db)
и отправляет владельцам HTML-письмо о том, что капсула скоро откроется.

Все имена ресурсов и адреса берутся из переменных окружения, в коде их нет:

    SES_REGION        регион (по умолчанию eu-central-1)
    SES_SENDER        подтверждённый адрес отправителя (identity)
    SES_CONFIG_SET    имя configuration set (необязательно)
    SES_SANDBOX_TO    если задан, все письма идут на этот адрес:
                      в sandbox получатель тоже должен быть подтверждён
    SES_TAG_NAME      имя тега письма (по умолчанию Lab)
    SES_TAG_VALUE     значение тега (по умолчанию individual)

    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, SES_DEFAULT_TO
                      нужны только для --source db

Примеры:
    python ses_notify.py --dry-run
    python ses_notify.py
    python ses_notify.py --break unverified
    python ses_notify.py --break noperm
    python ses_notify.py --break toolarge
    python ses_notify.py --break bounce
    python ses_notify.py --break complaint
    python ses_notify.py --break quota
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REGION = os.environ.get("SES_REGION", "eu-central-1")
SENDER = os.environ.get("SES_SENDER", "")
CONFIG_SET = os.environ.get("SES_CONFIG_SET", "")
SANDBOX_TO = os.environ.get("SES_SANDBOX_TO", "")
TAG_NAME = os.environ.get("SES_TAG_NAME", "Lab")
TAG_VALUE = os.environ.get("SES_TAG_VALUE", "individual")
DEFAULT_TO = os.environ.get("SES_DEFAULT_TO", "")

SIMULATOR = "simulator.amazonses.com"
BOUNCE_TO = "bounce@" + SIMULATOR
COMPLAINT_TO = "complaint@" + SIMULATOR

# Лимит SES v1 API: 10 МБ на письмо после base64. У v2 API лимит 40 МБ,
# поэтому проверка "слишком большое письмо" имеет смысл только через v1.
OVERSIZE_MB = 12


def fail(message, code=2):
    print("ОШИБКА: " + message)
    raise SystemExit(code)


def describe(exc):
    """Короткое описание ошибки AWS без стека."""
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        code = err.get("Code", "Unknown")
        msg = err.get("Message", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", "?")
        return "%s (HTTP %s): %s" % (code, status, msg)
    return "%s: %s" % (type(exc).__name__, exc)


def parse_open_at(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def human_date(value):
    dt = parse_open_at(value)
    if dt is None:
        return str(value)
    return dt.astimezone(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")


def days_left(value):
    dt = parse_open_at(value)
    if dt is None:
        return None
    return (dt - datetime.now(timezone.utc)).days


# ---------------------------------------------------------------- источники


def load_json(path):
    if not os.path.exists(path):
        fail("файл с капсулами не найден: " + path)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        data = data.get("items", [])
    if not data:
        fail("в файле нет капсул: " + path)
    return data


def load_db(days=7, limit=50):
    """Капсулы, которые откроются в ближайшие N дней, из RDS PostgreSQL."""
    try:
        import psycopg2
    except ImportError:
        fail("для --source db нужен psycopg2-binary: pip install psycopg2-binary")
    if not DEFAULT_TO:
        fail("для --source db задайте SES_DEFAULT_TO — адрес получателя")
    conn = psycopg2.connect(
        host=os.environ.get("DB_HOST"),
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ.get("DB_NAME"),
        user=os.environ.get("DB_USER"),
        password=os.environ.get("DB_PASSWORD"),
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                select id, title, open_at
                  from capsules
                 where opened_at is null
                   and open_at between now() and now() + (%s || ' days')::interval
                 order by open_at
                 limit %s
                """,
                (days, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [
        {"id": r[0], "title": r[1], "open_at": r[2], "email": DEFAULT_TO}
        for r in rows
    ]


# ------------------------------------------------------------------ письмо


def render(capsule):
    title = capsule.get("title") or "Без названия"
    when = human_date(capsule.get("open_at"))
    left = days_left(capsule.get("open_at"))
    if left is None:
        left_text = "совсем скоро"
    elif left <= 0:
        left_text = "уже сегодня"
    elif left == 1:
        left_text = "через 1 день"
    else:
        left_text = "через %d дн." % left

    subject = "Капсула «%s» откроется %s" % (title, when)

    text = (
        "Здравствуйте!\n\n"
        "Ваша капсула «%s» откроется %s (%s).\n"
        "Мы пришлём второе письмо, когда она станет доступна.\n\n"
        "TimeCapsule\n"
    ) % (title, when, left_text)

    html = """<!doctype html>
<html lang="ru"><body style="margin:0;padding:24px;background:#f4f4f7;
 font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1c1c1c">
 <div style="max-width:520px;margin:0 auto;background:#ffffff;border-radius:10px;
  padding:28px 30px;border:1px solid #e3e3ea">
  <p style="margin:0 0 18px;font-size:13px;letter-spacing:.08em;color:#6b6b80">
   TIMECAPSULE</p>
  <h1 style="margin:0 0 14px;font-size:22px;line-height:1.3">Капсула «%s»</h1>
  <p style="margin:0 0 8px;font-size:15px">Откроется <b>%s</b> &middot; %s.</p>
  <p style="margin:0 0 22px;font-size:15px;color:#4a4a5a">
   Мы пришлём второе письмо, когда капсула станет доступна.</p>
  <p style="margin:0;font-size:13px;color:#8a8a99;border-top:1px solid #eee;
   padding-top:14px">Письмо отправлено через Amazon SES, регион %s.</p>
 </div></body></html>""" % (title, when, left_text, REGION)

    return subject, text, html


def resolve_to(capsule):
    address = capsule.get("email") or DEFAULT_TO
    if SANDBOX_TO:
        return SANDBOX_TO
    if not address:
        fail("у капсулы %s нет адреса получателя" % capsule.get("id"))
    return address


# ------------------------------------------------------------------ отправка


def send_simple(client, capsule, to):
    subject, text, html = render(capsule)
    body = {
        "Simple": {
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {
                "Html": {"Data": html, "Charset": "UTF-8"},
                "Text": {"Data": text, "Charset": "UTF-8"},
            },
        }
    }
    kwargs = {
        "FromEmailAddress": SENDER,
        "Destination": {"ToAddresses": [to]},
        "Content": body,
        "EmailTags": [{"Name": TAG_NAME, "Value": TAG_VALUE}],
    }
    if CONFIG_SET:
        kwargs["ConfigurationSetName"] = CONFIG_SET
    return client.send_email(**kwargs)["MessageId"]


def send_oversize(client_v1):
    """Письмо на 12 МБ через SES v1 API: лимит 10 МБ после base64."""
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["Subject"] = "TimeCapsule: проверка лимита размера"
    msg["From"] = SENDER
    msg["To"] = "success@" + SIMULATOR
    msg.set_content("Проверка ограничения SES v1: письмо больше 10 МБ.")
    msg.add_attachment(
        b"x" * (OVERSIZE_MB * 1024 * 1024),
        maintype="application",
        subtype="octet-stream",
        filename="big.bin",
    )
    kwargs = {
        "Source": SENDER,
        "Destinations": ["success@" + SIMULATOR],
        "RawMessage": {"Data": msg.as_bytes()},
    }
    if CONFIG_SET:
        kwargs["ConfigurationSetName"] = CONFIG_SET
    return client_v1.send_raw_email(**kwargs)["MessageId"]


def print_quota(client_v1):
    q = client_v1.get_send_quota()
    print("Квота отправки в регионе %s:" % REGION)
    print("  за 24 часа:        %.0f" % float(q.get("Max24HourSend", 0)))
    print("  отправлено за 24 ч: %.0f" % float(q.get("SentLast24Hours", 0)))
    print("  писем в секунду:    %.0f" % float(q.get("MaxSendRate", 0)))
    return q


# --------------------------------------------------------------------- main


def main():
    parser = argparse.ArgumentParser(
        description="TimeCapsule: напоминания о капсулах через Amazon SES"
    )
    parser.add_argument("--source", choices=["json", "db"], default="json")
    parser.add_argument("--file", default="capsules.json")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--to", help="переопределить получателя (для проверок)")
    parser.add_argument("--dry-run", action="store_true",
                        help="показать письма, ничего не отправляя")
    parser.add_argument("--break", dest="break_mode",
                        choices=["unverified", "toolarge", "bounce",
                                 "complaint", "quota", "noperm"],
                        help="сценарий проверки «что будет, если»")
    args = parser.parse_args()

    if not SENDER:
        fail("задайте SES_SENDER — подтверждённый адрес отправителя")

    print("Регион:      %s" % REGION)
    print("Отправитель: %s" % SENDER)
    print("Config set:  %s" % (CONFIG_SET or "не задан"))
    if SANDBOX_TO:
        print("Sandbox:     все письма -> %s" % SANDBOX_TO)
    print()

    sesv2 = boto3.client("sesv2", region_name=REGION)
    sesv1 = boto3.client("ses", region_name=REGION)

    if args.break_mode == "quota":
        print_quota(sesv1)
        return 0

    if args.break_mode == "toolarge":
        print("Проверка: письмо %.0f МБ через SES v1 API (лимит 10 МБ)" % OVERSIZE_MB)
        try:
            message_id = send_oversize(sesv1)
        except (ClientError, BotoCoreError) as exc:
            print("Результат: %s" % describe(exc))
            return 0
        print("Неожиданно отправлено: %s" % message_id)
        return 1

    capsules = load_db(limit=args.limit) if args.source == "db" else load_json(args.file)
    capsules = capsules[: args.limit]

    if args.break_mode == "unverified":
        target = "nobody@example.com"
        print("Проверка: неподтверждённый получатель %s" % target)
        try:
            send_simple(sesv2, capsules[0], target)
        except (ClientError, BotoCoreError) as exc:
            print("Результат: %s" % describe(exc))
            return 0
        print("Неожиданно отправлено")
        return 1

    if args.break_mode == "bounce":
        print("Проверка: отбой (bounce) через симулятор %s" % BOUNCE_TO)
        try:
            message_id = send_simple(sesv2, capsules[0], BOUNCE_TO)
        except (ClientError, BotoCoreError) as exc:
            print("Результат: %s" % describe(exc))
            return 1
        print("Принято SES: %s — событие Bounce появится в SNS" % message_id)
        return 0

    if args.break_mode == "complaint":
        print("Проверка: жалоба (complaint) через симулятор %s" % COMPLAINT_TO)
        try:
            message_id = send_simple(sesv2, capsules[0], COMPLAINT_TO)
        except (ClientError, BotoCoreError) as exc:
            print("Результат: %s" % describe(exc))
            return 1
        print("Принято SES: %s — событие Complaint появится в SNS" % message_id)
        return 0

    if args.break_mode == "noperm":
        print("Проверка: в политике роли нет ses:SendEmail")

    if args.dry_run:
        for capsule in capsules:
            subject, text, _ = render(capsule)
            print("[dry-run] капсула %s -> %s" % (capsule.get("id"), resolve_to(capsule)))
            print("  тема: %s" % subject)
            print("  текст: %s" % text.splitlines()[2])
        return 0

    failures = 0
    for capsule in capsules:
        to = args.to or resolve_to(capsule)
        try:
            message_id = send_simple(sesv2, capsule, to)
        except (ClientError, BotoCoreError) as exc:
            failures += 1
            print("капсула %-4s -> %-38s ОШИБКА  %s"
                  % (capsule.get("id"), to, describe(exc)))
        else:
            print("капсула %-4s -> %-38s отправлено  %s"
                  % (capsule.get("id"), to, message_id))

    print()
    print("Итого: %d из %d" % (len(capsules) - failures, len(capsules)))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
