"""Player-chart visual language and one-shot, reduced-motion aware reveals."""
from __future__ import annotations

from datetime import date
from functools import lru_cache

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.colors import to_hex, to_rgb
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties, fontManager
from matplotlib.patches import Rectangle
from matplotlib.ticker import MaxNLocator, PercentFormatter
from PyQt6.QtCore import QEasingCurve, QVariantAnimation
from PyQt6.QtWidgets import QSizePolicy

from config.i18n import tr
from config.theme_tokens import chart_colors


def ink_mix(ink, base, amount):
    return to_hex([a*amount+b*(1-amount) for a,b in zip(to_rgb(ink),to_rgb(base))])


@lru_cache(maxsize=1)
def scorecard_font():
    available = {font.name for font in fontManager.ttflist}
    order = ("DejaVu Sans","Malgun Gothic","Yu Gothic","Meiryo","Noto Sans CJK KR","Noto Sans CJK JP")
    return FontProperties(family=[name for name in order if name in available])


def format_labels(ax):
    font = scorecard_font()
    for label in [*ax.get_xticklabels(),*ax.get_yticklabels(),ax.xaxis.label,ax.yaxis.label]:
        size = label.get_fontsize()
        label.set_fontproperties(font)
        label.set_fontsize(size)


def apply_axes(ax, title="", *, grid="y"):
    colors = chart_colors()
    palette = dict(colors, grid=ink_mix(colors["text"],colors["axes"],.12),
                   track=ink_mix(colors["text"],colors["axes"],.08))
    ax.figure.set_facecolor(colors["figure"])
    ax.set_facecolor(colors["axes"])
    ax.spines[:].set_visible(False)
    ax.tick_params(colors=colors["muted"], length=0, pad=5, labelsize=9)
    ax.xaxis.label.set(color=colors["text"], fontsize=9)
    ax.yaxis.label.set(color=colors["text"], fontsize=9)
    ax.set_axisbelow(True)
    ax.grid(False)
    if grid:
        ax.grid(axis=grid, color=palette["grid"], linewidth=.65)
        target = ax.yaxis if grid=="y" else ax.xaxis
        target.set_major_locator(MaxNLocator(nbins=5,min_n_ticks=3))
    font=scorecard_font().copy();font.set_weight("bold")
    if title:
        ax.set_title(tr(title),loc="left",fontproperties=font,fontsize=13,color=colors["text"],pad=8)
    format_labels(ax)
    return palette


def chart_figure(title, *, grid="y", kind="trend"):
    fig = Figure(figsize=(7,2.5),layout="constrained")
    fig._atlas_kind = kind
    ax = fig.add_subplot()
    return fig,ax,apply_axes(ax,title,grid=grid)


def mark_bar(patch, direction="height"):
    patch._atlas_bar = direction
    return patch


def runway_bars(ax, rows, *, percents=False, diverging=False, labels=None):
    """Draw from real zero. N/A is not silently converted into a bar."""
    palette = apply_axes(ax,grid="x")
    if not rows:
        return
    y = list(range(len(rows)))
    values = [value for _,value in rows]
    ax.set_yticks(y,[tr(name) for name,_ in rows])
    ax.set_ylim(len(rows)-.52,-.52)
    if percents:
        ax.set_xlim(0,100)
        ax.set_xticks([0,25,50,75,100])
        ax.xaxis.set_major_formatter(PercentFormatter(100,decimals=0))
    else:
        lo,hi=min([0]+[v for v in values if v is not None]),max([0]+[v for v in values if v is not None])
        pad=max((hi-lo)*.15,.8)
        ax.set_xlim(lo-pad if lo<0 else 0,hi+pad)
        if diverging:
            ax.axvline(0,color=palette["border"],linewidth=.9)
    thickness = .48 if len(rows)>1 else .34
    for i,value in enumerate(values):
        if percents:
            ax.barh(i,100,height=thickness,color=palette["track"],zorder=2)
        if value is not None:
            hue=(ink_mix(palette["text"],palette["axes"],.54) if diverging and value<0 else palette["primary"])
            mark_bar(ax.barh(i,value,height=thickness,color=hue,zorder=3)[0],"width")
        displayed = labels[i] if labels is not None else (
            "\u2014" if value is None else f"{value:.1f}%" if percents else f"{value:+.1f}" if diverging and value else f"{value:.1f}")
        note = ax.text(1.035,i,displayed,transform=ax.get_yaxis_transform(),
                       color=palette["text"],fontsize=9.5,va="center")
        note._atlas_label = True
    format_labels(ax)


def single_rate(ax, title, value):
    if value is None:
        return
    hue = chart_colors()
    mark_bar(ax.bar([0],[value],width=.31,color=hue["primary"],zorder=3)[0])
    ax.set_xlim(-.6,.6)
    ax.set_yticks([0,25,50,75,100])
    ax.yaxis.set_major_formatter(PercentFormatter(100,decimals=0))
    ax.set_xticks([])
    ax.set_ylim(0,107)
    note=ax.annotate(f"{value:.1f}%",(0,value),xytext=(0,6),textcoords="offset points",
                     ha="center",color=hue["text"],fontsize=13,weight="semibold")
    note._atlas_label=True


def set_period_ticks(ax, labels):
    """Use actual date spacing when periods are calendar dates, no interpolation."""
    labels = [str(label) for label in labels]
    try:
        xs = [date.fromisoformat(label if len(label)==10 else label+"-01" if len(label)==7 else label+"-01-01").toordinal()
              for label in labels if len(label) in (4,7,10)]
        if len(xs)!=len(labels) or any(b<=a for a,b in zip(xs,xs[1:])):
            raise ValueError
    except (ValueError,OverflowError):
        xs = list(range(len(labels)))
    ax._atlas_ticks = (xs,labels)
    return xs


def fit_period_ticks(ax, width):
    if not hasattr(ax,"_atlas_ticks"):
        return
    xs,labels=ax._atlas_ticks
    if not labels: return
    longest=max(map(len,labels))
    budget=max(2,min(9,int((width-112)/max(45, 7.5*longest+16))))
    n=min(budget,len(labels))
    selected=tuple(round(i*(len(labels)-1)/(n-1)) for i in range(n)) if n>1 else (0,)
    if selected == getattr(ax,"_atlas_selected",None): return
    ax._atlas_selected=selected
    ax.set_xticks([xs[i] for i in selected],[labels[i] for i in selected],rotation=0)
    format_labels(ax)


def observations(ax, xs, ys, metric, *, end_label=None):
    colors=chart_colors()
    xs=list(xs)
    ys=np.asarray(ys,dtype=float)
    if not len(xs) or not np.isfinite(ys).any(): return
    line=ax.plot(xs,ys,color=colors["primary"],linewidth=2.05,marker="o",markersize=4.5,
                 markerfacecolor=colors["axes"],markeredgewidth=1.4,label=metric,
                 solid_capstyle="round",zorder=3)[0]
    line._atlas_trace = True
    ax.margins(x=.075 if not end_label else .12,y=.19)
    if end_label and len(xs)>1 and np.isfinite(ys[-1]):
        last=ax.scatter(xs[-1],ys[-1],s=30,color=colors["primary"],linewidth=.8,
                        edgecolor=colors["axes"],zorder=4)
        last._atlas_trace=True
        tag=ax.annotate(end_label,(xs[-1],ys[-1]),xytext=(-2,10),
                        textcoords="offset points",ha="right",fontsize=10,weight="semibold",color=colors["text"])
        tag._atlas_label=True
        tag.set_in_layout(False)


class ScorecardCanvas(FigureCanvasQTAgg):
    """Only the visible tab animates once, with layout and model values retained."""
    def __init__(self,figure):
        super().__init__(figure)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self._score_motion=None
        self._score_art=[]
        self._score_layout=None
        self._score_last=-1.
        self.reveal_pending=False
        self.reveal_consumed=None

    def resizeEvent(self,event):
        for ax in self.figure.axes:
            fit_period_ticks(ax,event.size().width())
        super().resizeEvent(event)

    def showEvent(self,event):
        super().showEvent(event)
        self.start_reveal()

    def hideEvent(self,event):
        self.finish_reveal()
        super().hideEvent(event)

    def arm_reveal(self, ready=True, consumed=None):
        self.finish_reveal()
        self.reveal_pending=ready
        self.reveal_consumed=consumed
        if self.isVisible():
            self.start_reveal()

    def start_reveal(self):
        if not self.reveal_pending or not self.isVisible(): return
        from ui.motion import reduced_motion
        self.reveal_pending=False
        if self.reveal_consumed:
            self.reveal_consumed()
        if reduced_motion(): return
        for ax in self.figure.axes:
            bars=[p for p in ax.patches if hasattr(p,"_atlas_bar")]
            for i,bar in enumerate(bars):
                attr=bar._atlas_bar
                self._score_art.append(("bar",bar,attr,getattr(bar,"get_"+attr)(),.18*i/max(len(bars)-1,1)))
            for art in [*ax.lines,*ax.collections]:
                if getattr(art,"_atlas_trace",False):
                    clip=Rectangle((0,0),1,1,transform=ax.transAxes)
                    self._score_art.append(("trace",art,clip,art.get_clip_path(),art.get_clip_box()))
            for art in [*ax.texts,*ax.lines,*ax.patches]:
                if getattr(art,"_atlas_label",False) or getattr(art,"_atlas_fade",False):
                    self._score_art.append(("fade",art,art.get_alpha(),None,None))
        if not self._score_art: return
        self.draw()    # Solve text and axes layout once, then hold it for all frames.
        self._score_layout=self.figure.get_layout_engine()
        if self._score_layout is not None:
            self.figure.set_layout_engine("none")
        ani=QVariantAnimation(self)
        self._score_motion=ani
        self._score_last=-1.
        ani.setDuration(375)
        ani.setStartValue(0.)
        ani.setEndValue(1.)
        ani.setEasingCurve(QEasingCurve.Type.OutCubic)
        ani.valueChanged.connect(self._score_frame)
        ani.finished.connect(self.finish_reveal)
        self._score_frame(0.)
        self.draw()
        ani.start()

    def _score_frame(self,value):
        value=float(value)
        if value-self._score_last<.038 and value<1.: return
        self._score_last=value
        for kind,art,a,b,c in self._score_art:
            if kind=="bar": getattr(art,"set_"+a)(b*max(0.,(value-c)/(1-c)))
            elif kind=="trace":
                a.set_width(value)
                art.set_clip_path(a)
            else: art.set_alpha(max(0.,min(1.,(value-.62)/.38))*(1. if a is None else a))
        self.draw_idle()

    def finish_reveal(self):
        ani=self._score_motion
        if ani is None: return
        self._score_motion=None
        ani.stop();ani.deleteLater()
        for kind,art,a,b,c in self._score_art:
            if kind=="bar": getattr(art,"set_"+a)(b)
            elif kind=="trace":
                art.set_clip_path(b)
                art.set_clip_box(c)
            else: art.set_alpha(a)
        self._score_art.clear()
        if self._score_layout is not None:
            self.figure.set_layout_engine(self._score_layout)
        self._score_layout=None
        self.draw_idle()
