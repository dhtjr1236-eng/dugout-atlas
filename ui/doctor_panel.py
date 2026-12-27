"""In-app source diagnostics and safe one-click recovery panel (Dugout Doctor)."""
from __future__ import annotations

import json
import sqlite3
from typing import Callable

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config.i18n import tr
from config.theme_tokens import active_accent, active_theme, tokens_for
from services.doctor_service import (
    DoctorReport,
    execute_doctor_action,
    load_authority,
    run_doctor,
)
from services.settings_service import diagnostics
from ui.source_guide import safe_source_url


class DoctorPanel(QWidget):
    """Flat, hairline-structured diagnostic workbench embedded in Settings -> Diagnostics."""

    def __init__(
        self,
        controller,
        export_button: QPushButton,
        on_status: Callable[[str], None] | None = None,
        on_needs_refresh: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("doctorPanel")
        self.controller = controller
        self._on_status = on_status
        self._on_needs_refresh = on_needs_refresh
        self._busy = False
        self._action_buttons: list[QPushButton] = []
        self._report: DoctorReport | None = None
        self._authority_actions = {
            row["id"]: row for row in load_authority().get("actions", [])
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 10, 6, 8)
        root.setSpacing(10)

        # Header strip: verdict dot + label + identity badge + recheck button
        header = QHBoxLayout()
        header.setSpacing(8)
        self.verdict_dot = QLabel("●")
        self.verdict_dot.setObjectName("doctorVerdictDot")
        self.verdict_dot.setFixedWidth(14)
        header.addWidget(self.verdict_dot)

        self.verdict_label = QLabel()
        self.verdict_label.setObjectName("homeSection")
        self.verdict_label.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.verdict_label, 1)

        self.identity_badge = QLabel()
        self.identity_badge.setObjectName("doctorIdentityBadge")
        self.identity_badge.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.identity_badge)

        self.recheck_button = QPushButton(tr("Re-check"))
        self.recheck_button.clicked.connect(self.refresh_report)
        header.addWidget(self.recheck_button)
        root.addLayout(header)

        # Compact 4-column status strip (flat, hairline-bordered)
        self.summary_strip = QFrame()
        self.summary_strip.setObjectName("doctorSummaryStrip")
        grid = QGridLayout(self.summary_strip)
        grid.setContentsMargins(12, 8, 12, 8)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        self._metric_values: dict[str, QLabel] = {}
        for col, (key, caption) in enumerate((
            ("sqlite", tr("Database")),
            ("bref_snap", tr("B-Ref snapshot")),
            ("bref_net", tr("B-Ref network")),
            ("cached", tr("Cached rows")),
        )):
            cap = QLabel(caption)
            cap.setObjectName("subtitle")
            cap.setTextFormat(Qt.TextFormat.PlainText)
            val = QLabel("-")
            val.setObjectName("doctorMetricValue")
            val.setTextFormat(Qt.TextFormat.PlainText)
            grid.addWidget(cap, 0, col)
            grid.addWidget(val, 1, col)
            grid.setColumnStretch(col, 1)
            self._metric_values[key] = val
        root.addWidget(self.summary_strip)

        # Scrollable findings list (flat rows separated by hairlines)
        self.findings_scroll = QScrollArea()
        self.findings_scroll.setWidgetResizable(True)
        self.findings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.findings_container = QWidget()
        self.findings_layout = QVBoxLayout(self.findings_container)
        self.findings_layout.setContentsMargins(0, 2, 0, 2)
        self.findings_layout.setSpacing(0)
        self.findings_scroll.setWidget(self.findings_container)
        root.addWidget(self.findings_scroll, 1)

        # Footer action strip: toggle raw JSON + export button
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.toggle_raw_button = QPushButton(tr("Show raw JSON"))
        self.toggle_raw_button.setCheckable(True)
        self.toggle_raw_button.toggled.connect(self._toggle_raw)
        footer.addWidget(self.toggle_raw_button)
        footer.addStretch(1)
        footer.addWidget(export_button)
        root.addLayout(footer)

        self.raw_report = QPlainTextEdit()
        self.raw_report.setReadOnly(True)
        self.raw_report.setMaximumHeight(160)
        self.raw_report.setVisible(False)
        root.addWidget(self.raw_report)

        self._apply_tokens()
        self.refresh_report()

    def _apply_tokens(self) -> None:
        t = tokens_for(active_theme(), active_accent())
        self.summary_strip.setStyleSheet(
            f"QFrame#doctorSummaryStrip {{ background-color: {t['--color-surface']}; "
            f"border: 1px solid {t['--color-border']}; border-radius: {t['--panel-radius']}; }}"
            f"QFrame#doctorSummaryStrip QLabel {{ background: transparent; border: none; }}"
        )
        self.identity_badge.setStyleSheet(
            f"QLabel#doctorIdentityBadge {{ color: {t['--color-text-muted']}; "
            f"background-color: {t['--color-surface-muted']}; "
            f"border: 1px solid {t['--color-border']}; border-radius: 5px; "
            f"padding: 2px 8px; font-size: 9pt; }}"
        )

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.recheck_button.setEnabled(not busy)
        for btn in self._action_buttons:
            btn.setEnabled(not busy)

    def _toggle_raw(self, checked: bool) -> None:
        self.raw_report.setVisible(checked)
        self.toggle_raw_button.setText(tr("Hide raw JSON") if checked else tr("Show raw JSON"))

    def _clear_findings(self) -> None:
        self._action_buttons.clear()
        while self.findings_layout.count():
            item = self.findings_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def refresh_report(self) -> None:
        self._apply_tokens()
        t = tokens_for(active_theme(), active_accent())
        bref_svc = getattr(getattr(self.controller, "players", None), "bref", None)
        bref_store = getattr(bref_svc, "local_store", None)
        report = run_doctor(self.controller.db, bref_store=bref_store)
        self._report = report

        verdict_meta = {
            "healthy": (tr("All data sources ready"), t["--color-success"]),
            "attention": (tr("Attention recommended"), t["--color-warning"]),
            "action_needed": (tr("Action needed"), t["--color-danger"]),
        }
        v_text, v_color = verdict_meta.get(report.verdict, (report.verdict, t["--color-text-muted"]))
        self.verdict_dot.setStyleSheet(f"color: {v_color}; font-size: 11pt; background: transparent; border: none;")
        self.verdict_label.setText(v_text)
        self.identity_badge.setText(
            tr("Dev isolated") if report.identity == "dev" else tr("Standard profile")
        )

        self._metric_values["sqlite"].setText(tr("OK") if report.sqlite_ok else tr("Error"))
        if report.bref_snapshot_present:
            age = f" ({report.bref_snapshot_age_days}d)" if report.bref_snapshot_age_days is not None else ""
            self._metric_values["bref_snap"].setText(f"{tr('Imported')}{age}")
        else:
            self._metric_values["bref_snap"].setText(tr("Not imported"))
        self._metric_values["bref_net"].setText(
            tr("Paused (403/429)") if report.bref_breaker_open else tr("Ready")
        )
        self._metric_values["cached"].setText(f"{sum(report.source_counts.values()):,}")

        self._clear_findings()
        if not report.findings:
            empty = QLabel(tr("No issues detected across database, dependencies, and local data sources."))
            empty.setObjectName("subtitle")
            empty.setWordWrap(True)
            empty.setContentsMargins(4, 10, 4, 10)
            self.findings_layout.addWidget(empty)
        else:
            sev_colors = {
                "error": t["--color-danger"],
                "warning": t["--color-warning"],
                "info": t["--color-primary"],
            }
            for idx, finding in enumerate(report.findings):
                row = QFrame()
                row.setObjectName("doctorFindingRow")
                border_top = f"border-top: 1px solid {t['--color-border']};" if idx > 0 else "border-top: none;"
                row.setStyleSheet(
                    f"QFrame#doctorFindingRow {{ {border_top} background: transparent; }}"
                    f"QFrame#doctorFindingRow QLabel {{ background: transparent; border: none; }}"
                )
                box = QVBoxLayout(row)
                box.setContentsMargins(4, 10, 4, 12)
                box.setSpacing(6)

                top = QHBoxLayout()
                top.setSpacing(8)
                code_lbl = QLabel(finding.code)
                code_lbl.setTextFormat(Qt.TextFormat.PlainText)
                c_tone = sev_colors.get(finding.severity, t["--color-text-muted"])
                code_lbl.setStyleSheet(
                    f"color: {c_tone}; font-weight: 600; font-size: 9pt; "
                    f"background: transparent; border: none;"
                )
                top.addWidget(code_lbl)

                title_lbl = QLabel(tr(finding.title))
                title_lbl.setTextFormat(Qt.TextFormat.PlainText)
                title_lbl.setWordWrap(True)
                title_lbl.setStyleSheet("font-weight: 600; background: transparent; border: none;")
                top.addWidget(title_lbl, 1)
                box.addLayout(top)

                if finding.evidence:
                    ev_lbl = QLabel(" · ".join(tr(e) for e in finding.evidence))
                    ev_lbl.setObjectName("subtitle")
                    ev_lbl.setTextFormat(Qt.TextFormat.PlainText)
                    ev_lbl.setWordWrap(True)
                    box.addWidget(ev_lbl)

                if finding.fixes:
                    fix_lbl = QLabel(tr(finding.fixes[0]))
                    fix_lbl.setTextFormat(Qt.TextFormat.PlainText)
                    fix_lbl.setWordWrap(True)
                    box.addWidget(fix_lbl)

                if finding.action_ids:
                    btn_row = QHBoxLayout()
                    btn_row.setSpacing(6)
                    for action_id in finding.action_ids:
                        meta = self._authority_actions.get(action_id)
                        if meta is None:
                            continue
                        btn = QPushButton(tr(meta["label"]))
                        btn.setToolTip(tr(meta["description"]))
                        btn.setEnabled(not self._busy)
                        btn.clicked.connect(
                            lambda checked=False, aid=action_id: self._run_action(aid)
                        )
                        btn_row.addWidget(btn)
                        self._action_buttons.append(btn)
                    btn_row.addStretch(1)
                    box.addLayout(btn_row)

                self.findings_layout.addWidget(row)

        self.findings_layout.addStretch(1)

        from config.preferences import read_preferences
        combined = diagnostics(self.controller.db, read_preferences())
        combined["doctor"] = report.to_dict()
        self.raw_report.setPlainText(json.dumps(combined, ensure_ascii=False, indent=2))

    def _run_action(self, action_id: str) -> None:
        if self._busy:
            return
        bref_svc = getattr(getattr(self.controller, "players", None), "bref", None)
        try:
            if action_id == "bref.openDownloadPage":
                result = execute_doctor_action(action_id, self.controller.db, bref_service=bref_svc)
                url = safe_source_url(result.details.get("url"))
                if url:
                    QDesktopServices.openUrl(QUrl(url))
                self._emit_status(tr(result.message))
                return

            if action_id == "bref.importLocalFile":
                chosen, _ = QFileDialog.getOpenFileName(
                    self,
                    tr("Import B-Ref file"),
                    "",
                    "WAR Archives (*.zip *.txt *.csv);;All Files (*)",
                )
                if not chosen:
                    return
                result = execute_doctor_action(
                    action_id,
                    self.controller.db,
                    bref_service=bref_svc,
                    import_path=chosen,
                )
                if self._on_needs_refresh:
                    self._on_needs_refresh()
                self._emit_status(tr(result.message))
                self.refresh_report()
                return

            if action_id == "cache.clearAll":
                answer = QMessageBox.question(
                    self,
                    tr("Clear all caches"),
                    tr("Clear downloaded caches? Imported B-Ref files and favorites will be kept."),
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return

            result = execute_doctor_action(action_id, self.controller.db, bref_service=bref_svc)
            if action_id in {"bref.resetBreaker", "cache.clearAll"} and self._on_needs_refresh:
                self._on_needs_refresh()
            self._emit_status(tr(result.message))
            self.refresh_report()
        except (OSError, ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, tr("Diagnostics"), str(exc))

    def _emit_status(self, message: str) -> None:
        if self._on_status is not None:
            self._on_status(message)
