#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Схема устройства Amazon SES для отчёта (вариант A)."""

import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "img", "ses-architecture.png")

INK = "#1c1c1c"
MUTED = "#5b5b6b"
BLUE = "#dbe7fb"
BLUE_EDGE = "#4a6fa5"
ORANGE = "#fde9d7"
ORANGE_EDGE = "#c1743a"
GREEN = "#e2f2e6"
GREEN_EDGE = "#4f8a5f"
GREY = "#f1f1f5"
GREY_EDGE = "#9a9aab"


def box(ax, x, y, w, h, text, face, edge, size=9.5):
    ax.add_patch(FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=1.3, facecolor=face, edgecolor=edge))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center",
            fontsize=size, color=INK, linespacing=1.5)


def arrow(ax, start, end, label="", lx=0.0, ly=0.0, size=8.0):
    ax.add_patch(FancyArrowPatch(
        start, end, arrowstyle="-|>", mutation_scale=14, linewidth=1.3,
        color=MUTED, shrinkA=2, shrinkB=2))
    if label:
        mx = (start[0] + end[0]) / 2 + lx
        my = (start[1] + end[1]) / 2 + ly
        ax.text(mx, my, label, ha="center", va="center", fontsize=size,
                color=MUTED, linespacing=1.35,
                bbox=dict(facecolor="white", edgecolor="none", pad=1.4))


fig, ax = plt.subplots(figsize=(11.6, 5.6))
ax.set_xlim(0, 12)
ax.set_ylim(0, 6.0)
ax.axis("off")

box(ax, 0.25, 3.25, 2.60, 2.45,
    "EC2  ind-ses-runner\n\nses_notify.py\n\nIAM-роль ind-ses-role\n"
    "(ключей доступа нет)",
    BLUE, BLUE_EDGE, size=9.0)

box(ax, 4.05, 3.15, 3.00, 2.70,
    "Amazon SES\n\nidentity\nподтверждённый адрес\n\n"
    "configuration set\nind-timecapsule-ses\n\n"
    "sandbox:\n200 писем/сутки, 1/сек",
    ORANGE, ORANGE_EDGE, size=9.0)

box(ax, 8.30, 5.00, 3.55, 0.90,
    "Почтовый сервер получателя", GREEN, GREEN_EDGE, size=9.5)

box(ax, 8.30, 3.45, 1.55, 0.90, "SNS\nind-ses-events", GREY, GREY_EDGE, size=8.5)
box(ax, 10.35, 3.45, 1.55, 0.90, "SQS\nind-ses-events-q", GREY, GREY_EDGE, size=8.5)

arrow(ax, (2.85, 4.45), (4.05, 4.45), "SendEmail", ly=0.30)
arrow(ax, (7.05, 5.30), (8.30, 5.42), "DKIM,\nдоставка", ly=0.38, lx=-0.10)
arrow(ax, (7.05, 3.92), (8.30, 3.88), "события", ly=0.26, lx=-0.05)
arrow(ax, (9.85, 3.90), (10.35, 3.90))

ax.text(6.0, 2.55,
        "События: SEND, DELIVERY, BOUNCE, COMPLAINT — SES → SNS → SQS.",
        ha="center", va="center", fontsize=8.8, color=MUTED)
ax.text(6.0, 2.00,
        "Без configuration set SES не расскажет об отбое и жалобе.",
        ha="center", va="center", fontsize=8.8, color=MUTED)
ax.text(6.0, 1.30,
        "Ключей доступа нет: запросы подписываются временными ключами\n"
        "роли инстанса, а права ограничены одной подтверждённой identity.",
        ha="center", va="center", fontsize=8.8, color=MUTED, linespacing=1.6)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
fig.savefig(OUT, dpi=170, bbox_inches="tight", facecolor="white")
print("готово:", OUT)
