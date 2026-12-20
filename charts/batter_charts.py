from __future__ import annotations

from config.i18n import tr

from typing import Any

import seaborn as sns
from matplotlib.figure import Figure

from config.theme_tokens import chart_colors
from services.stat_rules import finite
from charts.scorecard import (chart_figure, fit_period_ticks, format_labels, mark_bar,
                             observations, runway_bars, set_period_ticks, single_rate)


def _figure(title: str) -> tuple[Figure, Any]:
    fig, ax, _ = chart_figure(title)
    return fig, ax


def exit_velocity_distribution(statcast: dict[str, Any]) -> Figure:
    fig, ax = _figure("Exit Velocity Distribution")
    values = statcast.get("Exit Velocities") or []
    if values:
        colors=chart_colors()
        sns.histplot(values, bins=18, kde=True, ax=ax, color=colors["primary"],
                     edgecolor=colors["axes"], linewidth=.75)
        for p in ax.patches: mark_bar(p)
        for line in ax.lines:
            line.set_linewidth(1.45)
            line._atlas_trace=True
        ax.set_ylim(bottom=0)
        ax.set_xlabel(tr("Exit velocity (mph)"))
        ax.set_ylabel(tr("Batted balls"))
        format_labels(ax)
    else:
        ax.text(
            0.5,
            0.5,
            "No Statcast batted-ball data",
            ha="center",
            va="center",
            transform=ax.transAxes,
            color=chart_colors()["text"],
        )
    return fig


def quality_contact(statcast: dict[str, Any]) -> Figure:
    fig, ax = _figure("Barrel % / Hard Hit % / Sweet Spot %")
    labels = ["Barrel %", "Hard Hit %", "Sweet Spot %"]
    values = [(label,finite(statcast.get(label))) for label in labels]
    if any(v is not None for _,v in values):
        runway_bars(ax,values,percents=True)
    return fig


def barrel_percentage(statcast: dict[str, Any]) -> Figure:
    fig, ax = _figure("Barrel %")
    value = finite(statcast.get("Barrel %"))
    fig._atlas_kind="metric"
    if value is None:
        ax.text(0.5, 0.5, "No Barrel% data", ha="center", va="center", transform=ax.transAxes, color=chart_colors()["text"])
    else:
        single_rate(ax,"Barrel %",value)
    return fig


def hard_hit_percentage(statcast: dict[str, Any]) -> Figure:
    fig, ax = _figure("Hard Hit %")
    value = finite(statcast.get("Hard Hit %"))
    fig._atlas_kind="metric"
    if value is None:
        ax.text(0.5, 0.5, "No Hard-Hit% data", ha="center", va="center", transform=ax.transAxes, color=chart_colors()["text"])
    else:
        single_rate(ax,"Hard Hit %",value)
    return fig


def _trend_rows(history: list[dict[str, Any]], metric: str) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    for row in history:
        period = row.get("Period", row.get("Season"))
        value = row.get(metric)
        if period is None or value is None:
            continue
        try:
            rows.append((str(period), float(value)))
        except (TypeError, ValueError):
            continue
    return rows


def _plot_trend(
    history: list[dict[str, Any]], metric: str, title: str, period_label: str
) -> Figure:
    fig, ax = _figure(f"{title} · {period_label}")
    rows = _trend_rows(history, metric)
    if not rows:
        ax.text(
            0.5,
            0.5,
            f"No {metric} trend data",
            ha="center",
            va="center",
            transform=ax.transAxes,
        )
        return fig

    labels = [label for label, _value in rows]
    values = [value for _label, value in rows]
    x = set_period_ticks(ax,labels)
    observations(ax,x,values,metric,end_label=f"{values[-1]:g}")
    fit_period_ticks(ax,660)
    ax.set_xlabel(tr("Period"))
    ax.set_ylabel(tr(metric))
    if metric == "wRC+":
        ax.axhline(100, linestyle="--", linewidth=.8,color=chart_colors()["border"])
    return fig


def war_history(history: list[dict[str, Any]], period_label: str = "Yearly") -> Figure:
    return _plot_trend(history, "WAR", "fWAR Trend", period_label)


def wrc_history(history: list[dict[str, Any]], period_label: str = "Yearly") -> Figure:
    return _plot_trend(history, "wRC+", "wRC+ Trend", period_label)
