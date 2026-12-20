from __future__ import annotations

from config.i18n import tr

from typing import Any

from matplotlib.figure import Figure

from config.theme_tokens import chart_colors
from services.stat_rules import finite
from charts.scorecard import chart_figure, fit_period_ticks, format_labels, observations, runway_bars, set_period_ticks


def _figure(title: str) -> tuple[Figure, Any]:
    fig, ax, _ = chart_figure(title)
    return fig, ax


def pitch_usage(pitches: list[dict[str, Any]]) -> Figure:
    fig, ax = _figure("Pitch Usage")
    rows = [row for row in pitches if row.get("Usage %") is not None]
    if rows:
        labels = [str(row.get("pitch_type")) for row in rows]
        values = [float(row.get("Usage %") or 0) for row in rows]
        fig._atlas_kind,fig._atlas_rows="bars",len(values)
        runway_bars(ax,list(zip(labels,values)),percents=True)
    else:
        ax.text(0.5, 0.5, "No pitch data", ha="center", va="center", transform=ax.transAxes, color=chart_colors()["text"])
    return fig


def run_value(pitches: list[dict[str, Any]]) -> Figure:
    fig, ax = _figure("Run Value by Pitch")
    rows = [row for row in pitches if row.get("Run Value") is not None]
    if rows:
        labels = [str(row.get("pitch_type")) for row in rows]
        values = [float(row.get("Run Value") or 0) for row in rows]
        fig._atlas_kind,fig._atlas_rows="bars",len(values)
        runway_bars(ax,list(zip(labels,values)),diverging=True)
        ax.set_xlabel(tr("Runs prevented"))
        format_labels(ax)
    else:
        ax.text(0.5, 0.5, "No run-value data", ha="center", va="center", transform=ax.transAxes, color=chart_colors()["text"])
    return fig


def velocity_history(history: list[dict[str, Any]]) -> Figure:
    """Plot Statcast primary-fastball velocity trend for the active period."""
    fig, ax = _figure("Average Fastball Velocity Trend")
    rows = [
        row for row in history
        if row.get("Period") is not None and row.get("Avg Velocity") is not None
    ]
    if rows:
        periods = [str(row["Period"]) for row in rows]
        values = [float(row.get("Avg Velocity") or 0) for row in rows]
        xs=set_period_ticks(ax,periods)
        observations(ax,xs,values,"mph",end_label=f"{values[-1]:.1f}")
        fit_period_ticks(ax,660)
        ax.set_ylabel(tr("mph"))
        pitch = next((str(row.get("Pitch")) for row in rows if row.get("Pitch")), "Fastball")
        ax.set_xlabel(tr(f"Period · {pitch}"))
        format_labels(ax)
    else:
        ax.text(
            0.5,
            0.5,
            "Statcast velocity history unavailable",
            ha="center",
            va="center",
            transform=ax.transAxes,
            color=chart_colors()["text"],
        )
    return fig


def whiff_by_pitch(pitches: list[dict[str, Any]]) -> Figure:
    fig, ax = _figure("Whiff % by Pitch")
    rows = [row for row in pitches if row.get("Whiff %") is not None]
    if rows:
        labels = [str(row.get("pitch_type")) for row in rows]
        values = [float(row.get("Whiff %") or 0) for row in rows]
        fig._atlas_kind,fig._atlas_rows="bars",len(values)
        runway_bars(ax,list(zip(labels,values)),percents=True)
    else:
        ax.text(0.5, 0.5, "No Whiff% data", ha="center", va="center", transform=ax.transAxes, color=chart_colors()["text"])
    return fig
