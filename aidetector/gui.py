"""PyQt5 desktop workbench for AIDetector.

The GUI is intentionally thin over the same orchestrator used by the CLI, so
both surfaces produce identical reports. All network/model work runs in a
QThread; the window never blocks while a scan is in progress.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .aggregation import verdict_band
from .c2pa_validator import c2pa_display_lines
from .config import (
    APP_ROOT,
    CATEGORY_LABELS,
    ENGINE_BY_ID,
    ENGINE_ORDER,
    GROUP_BASE_WEIGHTS,
    GROUP_LABELS,
    GROUP_ORDER,
    PRESETS,
    PRESET_LABELS,
    load_settings,
)
from .errors import AIDetectorError, InputError
from .imaging import load_image_info, to_jpeg
from .orchestrator import REMOTE_ENGINES, default_report_paths, resolve_requested_engines, scan_image
from .reporting import save_report


COLORS = {
    "paper": "#F3F0E8",
    "ink": "#15251F",
    "muted": "#6C7C72",
    "line": "#DDD7CB",
    "card": "#FCFAF4",
    "forest": "#142820",
    "forest2": "#1B362C",
    "lime": "#C8EF7A",
    "muted_dark": "#A9BEB1",
    "orange": "#E16B43",
    "teal": "#1C7B68",
    "amber": "#D38A35",
    "bad": "#D75636",
}


IDLE_HINTS = (
    ("01", "选一张图片", "拖入左侧区域，或点击选择文件。\n图片不会进入版本控制或云端存储。"),
    ("02", "选择证据范围", "「均衡」用本地、在线来源与轻量视觉模型；「深度」再加入旗舰精查模型；「离线」只在本机完成。"),
    ("03", "读懂不确定性", "如果来源互相矛盾，工具会降低一致性评级，而不是强行给出确定答案。"),
)


def _label(text: str = "", object_name: str | None = None, *, wrap: bool = False, plain: bool = False):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLabel

    widget = QLabel(text)
    if object_name:
        widget.setObjectName(object_name)
    widget.setWordWrap(wrap)
    if plain:
        widget.setTextFormat(Qt.PlainText)
    return widget


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


class AnalysisWorker:
    """Factory helper to avoid importing QThread at module import time."""

    @staticmethod
    def create(source: str, settings: dict, mode: str, engine_ids: list[str] | None, proxy_override: str | None = None):
        from PyQt5.QtCore import QThread, pyqtSignal

        class _Worker(QThread):
            event = pyqtSignal(dict)
            finished_report = pyqtSignal(dict)
            failed = pyqtSignal(str, str)

            def run(self) -> None:
                try:
                    report = scan_image(
                        source,
                        settings,
                        mode=mode,
                        engine_ids=engine_ids,
                        proxy_override=proxy_override,
                        progress=lambda event: self.event.emit(event),
                    )
                    self.finished_report.emit(report)
                except AIDetectorError as exc:
                    self.failed.emit(exc.code, exc.message)
                except Exception as exc:
                    self.failed.emit("internal_error", f"{type(exc).__name__}: {exc}")

        return _Worker()


def build_stylesheet() -> str:
    return f"""
    QWidget {{
        color: {COLORS['ink']};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
        font-size: 13px;
    }}
    QMainWindow, QWidget#central {{ background: {COLORS['paper']}; }}
    QWidget#sidebar {{ background: {COLORS['forest']}; }}
    QLabel#brandMark {{
        background: {COLORS['lime']}; color: {COLORS['forest']};
        border-radius: 13px; font-family: Georgia, serif; font-size: 25px; font-weight: 700;
    }}
    QLabel#brandName {{ color: #F6F3E9; font-size: 21px; font-weight: 700; }}
    QLabel#brandSub {{ color: #9DB8AA; font-size: 9px; font-weight: 600; }}
    QLabel#editionPill {{
        color: #C8D8CC; background: #1C3A2F; border: 1px solid #385447;
        border-radius: 10px; padding: 4px 9px; font-size: 10px; font-weight: 600;
    }}
    QLabel#sideSection {{ color: #90AA9D; font-size: 10px; font-weight: 700; }}
    QFrame#dropZone {{ background: #1A342B; border: 1px dashed #4D6E60; border-radius: 16px; }}
    QFrame#dropZone:hover {{ background: #1D3A30; border-color: {COLORS['lime']}; }}
    QLabel#dropPlus {{ color: {COLORS['lime']}; font-family: Georgia, serif; font-size: 34px; font-weight: 400; }}
    QLabel#dropTitle {{ color: #F1F0E7; font-size: 14px; font-weight: 600; }}
    QLabel#dropHint {{ color: #8FAB9C; font-size: 11px; }}
    QLabel#fileTitle {{ color: #F3F1E7; font-size: 12px; font-weight: 600; }}
    QLabel#fileMeta {{ color: #9AB4A6; font-size: 11px; }}
    QPushButton#presetButton {{
        background: #1A342B; color: #C8D9CE; border: 1px solid #385347;
        border-radius: 10px; padding: 9px 5px; font-size: 12px; font-weight: 600;
    }}
    QPushButton#presetButton:hover {{ border-color: #82A58F; background: #204037; }}
    QPushButton#presetButton:checked {{ background: {COLORS['lime']}; color: {COLORS['forest']}; border-color: {COLORS['lime']}; }}
    QLabel#presetHint {{ color: #99B2A4; font-size: 11px; }}
    QPushButton#ghostButton {{
        background: transparent; color: #C6D7CC; border: none; text-align: left;
        font-size: 12px; padding: 5px 0;
    }}
    QPushButton#ghostButton:hover {{ color: {COLORS['lime']}; }}
    QLabel#selectedCount {{ color: #8DAA99; font-size: 11px; }}
    QPushButton#primary {{
        background: {COLORS['lime']}; color: {COLORS['forest']}; border: none;
        border-radius: 14px; font-size: 16px; font-weight: 700; padding: 15px 18px;
    }}
    QPushButton#primary:hover {{ background: #D9F896; }}
    QPushButton#primary:disabled {{ background: #334E41; color: #8EA89A; }}
    QLabel#statusLabel {{ color: #A8BFB2; font-size: 11px; }}
    QProgressBar#progressBar {{ background: #29453A; border: none; border-radius: 3px; }}
    QProgressBar#progressBar::chunk {{ background: {COLORS['lime']}; border-radius: 3px; }}
    QFrame#privacyCard {{ background: #193329; border: 1px solid #2C4A3D; border-radius: 13px; }}
    QLabel#privacyTitle {{ color: #C9DACC; font-size: 11px; font-weight: 700; }}
    QLabel#privacyBody {{ color: #91AA9C; font-size: 10px; }}
    QLabel#pageTitle {{ font-family: Georgia, "Songti SC", serif; font-size: 29px; font-weight: 600; }}
    QLabel#pageSub {{ color: {COLORS['muted']}; font-size: 10px; font-weight: 700; }}
    QLabel#runMeta {{ color: {COLORS['muted']}; font-size: 11px; }}
    QPushButton#exportButton {{
        background: {COLORS['card']}; color: {COLORS['ink']}; border: 1px solid {COLORS['line']};
        border-radius: 10px; padding: 9px 15px; font-size: 12px; font-weight: 600;
    }}
    QPushButton#exportButton:hover {{ border-color: #9DADA2; background: #FFFFFF; }}
    QPushButton#exportButton:disabled {{ color: #AEB8B1; background: #E9E5DB; border-color: #E3DFD5; }}
    QScrollArea#resultScroll {{ background: transparent; border: none; }}
    QWidget#scrollContent {{ background: transparent; }}
    QLabel#sectionKicker {{ color: {COLORS['muted']}; font-size: 10px; font-weight: 700; }}
    QLabel#sectionTitle {{ font-family: Georgia, "Songti SC", serif; font-size: 23px; font-weight: 600; }}
    QLabel#sectionNote {{ color: {COLORS['muted']}; font-size: 11px; }}
    QFrame#heroCard {{ background: {COLORS['forest']}; border-radius: 23px; }}
    QLabel#heroKicker {{ color: #A9C2B3; font-size: 10px; font-weight: 700; }}
    QLabel#summaryLabel {{ color: #D7E3DA; font-size: 13px; }}
    QLabel#confChip, QLabel#engineChip, QLabel#partialChip {{
        color: #E8F0E8; background: #213E33; border: 1px solid #3C5A4D;
        border-radius: 11px; padding: 5px 10px; font-size: 11px;
    }}
    QLabel#partialChip {{ color: #FFE1C6; border-color: #9C6747; background: #3A3027; }}
    QLabel#heroFoot {{ color: #91AD9D; font-size: 10px; }}
    QFrame#groupCard {{ background: {COLORS['card']}; border: 1px solid {COLORS['line']}; border-radius: 14px; }}
    QLabel#groupTitle {{ color: #485B50; font-size: 11px; font-weight: 600; }}
    QLabel#groupValue {{ font-family: Georgia, serif; font-size: 25px; font-weight: 600; }}
    QLabel#groupNote {{ color: {COLORS['muted']}; font-size: 10px; }}
    QFrame#engineCard, QFrame#engineCardError, QFrame#engineCardPending {{ background: {COLORS['card']}; border: 1px solid {COLORS['line']}; border-radius: 15px; }}
    QFrame#engineCardError {{ background: #FFF8F1; border-color: #E7C1AC; }}
    QFrame#engineCardPending {{ background: #FAF5E9; border: 1px dashed #CDBD98; }}
    QLabel#engineName {{ font-size: 14px; font-weight: 700; }}
    QLabel#engineEyebrow {{ color: {COLORS['muted']}; font-size: 9px; font-weight: 700; }}
    QLabel#engineSummary {{ color: #3F5448; font-size: 12px; }}
    QLabel#engineFindings {{ color: #3A5045; font-size: 12px; }}
    QLabel#engineAlt {{ color: #63766B; font-size: 11px; }}
    QLabel#engineMeta {{ color: #819187; font-size: 10px; }}
    QLabel#footnote {{ color: {COLORS['muted']}; font-size: 11px; }}
    QLabel#idleTitle {{ font-family: Georgia, "Songti SC", serif; font-size: 32px; font-weight: 600; }}
    QLabel#idleBody {{ color: {COLORS['muted']}; font-size: 13px; }}
    QLabel#hintIndex {{ color: {COLORS['orange']}; font-family: Georgia, serif; font-size: 21px; font-weight: 600; }}
    QLabel#hintTitle {{ font-size: 13px; font-weight: 700; }}
    QLabel#hintBody {{ color: {COLORS['muted']}; font-size: 11px; }}
    QFrame#hintCard {{ background: rgba(252, 250, 244, 185); border: 1px solid {COLORS['line']}; border-radius: 14px; }}
    QLabel#idleTip {{ color: #7C8B81; font-size: 11px; }}
    QDialog {{ background: {COLORS['paper']}; }}
    QCheckBox {{ color: {COLORS['ink']}; spacing: 9px; padding: 5px 0; }}
    QCheckBox::indicator {{ width: 17px; height: 17px; }}
    QCheckBox::indicator:unchecked {{ border: 1px solid #B5B3A7; background: #FCFAF4; border-radius: 4px; }}
    QCheckBox::indicator:checked {{ border: 1px solid {COLORS['forest']}; background: {COLORS['forest']}; border-radius: 4px; }}
    QPushButton#dialogPrimary {{ background: {COLORS['forest']}; color: #F8F3E8; border: none; border-radius: 10px; padding: 10px 20px; font-weight: 600; }}
    QPushButton#dialogSecondary {{ background: transparent; color: {COLORS['muted']}; border: 1px solid {COLORS['line']}; border-radius: 10px; padding: 10px 18px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px 0; }}
    QScrollBar::handle:vertical {{ background: #C8C3B6; border-radius: 4px; min-height: 32px; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    """


def make_app_icon():
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

    pixmap = QPixmap(96, 96)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(COLORS["forest"]))
    painter.drawRoundedRect(4, 4, 88, 88, 24, 24)
    painter.setPen(QColor(COLORS["lime"]))
    font = QFont("Georgia", 54)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "A")
    painter.end()
    return QIcon(pixmap)


def _make_drop_zone():
    from PyQt5.QtCore import Qt, pyqtSignal
    from PyQt5.QtWidgets import QFrame

    class DropZone(QFrame):
        clicked = pyqtSignal()
        fileDropped = pyqtSignal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("dropZone")
            self.setAcceptDrops(True)
            self.setCursor(Qt.PointingHandCursor)
            self.setMinimumHeight(185)
            self.setMaximumHeight(215)

        def mousePressEvent(self, event) -> None:
            if event.button() == 1:
                self.clicked.emit()
            super().mousePressEvent(event)

        def dragEnterEvent(self, event) -> None:
            if event.mimeData().hasUrls():
                event.acceptProposedAction()
            else:
                event.ignore()

        def dropEvent(self, event) -> None:
            urls = [url for url in event.mimeData().urls() if url.isLocalFile()]
            if urls:
                self.fileDropped.emit(urls[0].toLocalFile())
                event.acceptProposedAction()
            else:
                event.ignore()

    return DropZone


def _make_dial():
    from PyQt5.QtCore import QRectF, Qt
    from PyQt5.QtGui import QColor, QFont, QPainter, QPen
    from PyQt5.QtWidgets import QSizePolicy, QWidget

    class ScoreDial(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._probability: float | None = None
            self._tone = "neutral"
            self.setObjectName("scoreDial")
            self.setMinimumSize(270, 245)
            self.setMaximumWidth(300)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        def set_score(self, probability: float | None, tone: str) -> None:
            self._probability = probability
            self._tone = tone or "neutral"
            self.update()

        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            w, h = self.width(), self.height()
            side = min(w - 20, h - 22)
            rect = QRectF((w - side) / 2, 12, side, side)
            pen_width = max(11, int(side * 0.065))
            start_angle = 210 * 16
            full_span = 240 * 16
            base_pen = QPen(QColor("#304A3E"), pen_width, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(base_pen)
            painter.drawArc(rect, start_angle, -full_span)
            accent = {
                "ai": QColor("#EB805A"),
                "warn": QColor("#E7A151"),
                "human": QColor("#75D6BB"),
                "neutral": QColor("#D6C49A"),
            }.get(self._tone, QColor("#D6C49A"))
            if self._probability is not None:
                p = max(0.0, min(1.0, float(self._probability)))
                progress_pen = QPen(accent, pen_width, Qt.SolidLine, Qt.RoundCap)
                painter.setPen(progress_pen)
                painter.drawArc(rect, start_angle, -int(full_span * p))
            center_y = rect.center().y() + 1
            painter.setPen(QColor("#F5F2E8"))
            number = "—" if self._probability is None else str(int(round(float(self._probability) * 100)))
            font = QFont("Georgia", max(40, int(side * 0.245)))
            font.setBold(False)
            painter.setFont(font)
            number_rect = QRectF(0, center_y - side * 0.205, w - 18, side * 0.32)
            painter.drawText(number_rect, Qt.AlignCenter, number)
            if self._probability is not None:
                small_font = QFont("Segoe UI", max(12, int(side * 0.07)))
                small_font.setBold(True)
                painter.setFont(small_font)
                painter.setPen(accent)
                painter.drawText(QRectF(w * 0.5 + side * 0.12, center_y - side * 0.04, 42, 28), Qt.AlignLeft | Qt.AlignVCenter, "%")
            label_font = QFont("Microsoft YaHei UI", 10)
            label_font.setWeight(QFont.Medium)
            painter.setFont(label_font)
            painter.setPen(QColor("#ABC4B5"))
            painter.drawText(QRectF(0, center_y + side * 0.155, w, 28), Qt.AlignCenter, "AI 生成可能性 · 启发式加权")
            # Small scale labels at each end of the arc.
            scale_font = QFont("Segoe UI", 8)
            painter.setFont(scale_font)
            painter.setPen(QColor("#8FAE9D"))
            painter.drawText(QRectF(w * 0.12, h - 38, 80, 20), Qt.AlignLeft, "非 AI")
            painter.drawText(QRectF(w - 86, h - 38, 62, 20), Qt.AlignRight, "AI")
            painter.end()

    return ScoreDial


def _make_evidence_graph():
    from PyQt5.QtCore import QPointF, QRectF, Qt
    from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
    from PyQt5.QtWidgets import QWidget

    class EvidenceGraph(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setMinimumHeight(215)
            self.setMaximumHeight(245)

        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            center = QPointF(w / 2, h / 2 + 2)
            for radius, alpha in ((47, 170), (83, 130), (118, 105), (154, 75)):
                painter.setPen(QPen(QColor(180, 170, 146, alpha), 1))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(center, radius, radius)
            painter.setPen(QPen(QColor(199, 189, 165, 125), 1, Qt.DashLine))
            painter.drawLine(QPointF(center.x() - 190, center.y()), QPointF(center.x() + 190, center.y()))
            painter.drawLine(QPointF(center.x(), center.y() - 87), QPointF(center.x(), center.y() + 84))
            nodes = [
                (center.x() - 135, center.y() - 35, "SOURCE", "#8A7855", "元数据"),
                (center.x() - 75, center.y() + 55, "PIXELS", "#1C7B68", "本地模型"),
                (center.x() + 135, center.y() - 35, "ONLINE", "#C6633F", "在线检测"),
                (center.x() + 75, center.y() + 55, "VISION", "#75619A", "视觉专家"),
            ]
            for x, y, _, color, _cn in nodes:
                painter.setPen(QPen(QColor(180, 172, 150, 140), 1, Qt.DashLine))
                painter.drawLine(center, QPointF(x, y))
            # Central lens.
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#142820"))
            painter.drawEllipse(center, 31, 31)
            painter.setPen(QPen(QColor("#C8EF7A"), 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, 19, 19)
            painter.drawLine(QPointF(center.x() - 10, center.y()), QPointF(center.x() + 10, center.y()))
            painter.drawLine(QPointF(center.x(), center.y() - 10), QPointF(center.x(), center.y() + 10))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#C8EF7A"))
            painter.drawEllipse(center, 4, 4)
            for x, y, _en, color, cn in nodes:
                painter.setPen(QPen(QColor(214, 207, 190, 220), 1))
                painter.setBrush(QColor("#FCFAF4"))
                painter.drawEllipse(QPointF(x, y), 20, 20)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(color))
                painter.drawEllipse(QPointF(x, y), 6.5, 6.5)
                painter.setPen(QColor("#586B60"))
                font = QFont("Microsoft YaHei UI", 9)
                font.setWeight(QFont.Medium)
                painter.setFont(font)
                label_y = y - 39 if y < center.y() else y + 24
                painter.drawText(QRectF(x - 56, label_y, 112, 24), Qt.AlignCenter, cn)
            painter.end()

    return EvidenceGraph


class EngineDialog:
    @staticmethod
    def select(parent, current_ids: list[str]):
        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import (
            QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
        )

        dialog = QDialog(parent)
        dialog.setWindowTitle("自定义检测引擎")
        dialog.setModal(True)
        dialog.setMinimumWidth(510)
        root = QVBoxLayout(dialog)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(10)
        title = QLabel("选择要调用的证据来源")
        title.setStyleSheet("font-family: Georgia, 'Songti SC', serif; font-size: 23px; font-weight: 600;")
        root.addWidget(title)
        note = QLabel("在线检测器与视觉 API 会收到图片；取消勾选可缩小外发范围。关掉全部联网来源即等价于本地模式。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#6C7C72; font-size:12px;")
        root.addWidget(note)
        root.addSpacing(8)
        boxes = {}
        for engine_id in ENGINE_ORDER:
            info = ENGINE_BY_ID[engine_id]
            row = QFrame()
            row.setStyleSheet("QFrame { background:#FCFAF4; border:1px solid #DDD7CB; border-radius:11px; }")
            hl = QHBoxLayout(row)
            hl.setContentsMargins(12, 6, 12, 6)
            box = QCheckBox(info["name"])
            box.setChecked(engine_id in current_ids)
            box.setStyleSheet("QCheckBox { font-size:13px; font-weight:600; border:none; background:transparent; }")
            boxes[engine_id] = box
            meta = QLabel(("● 联网  " if engine_id in REMOTE_ENGINES else "● 本机  ") + info["short"])
            meta.setStyleSheet("color:#73857A; font-size:11px; border:none; background:transparent;")
            meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            hl.addWidget(box, 1)
            hl.addWidget(meta)
            root.addWidget(row)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("dialogSecondary")
        ok = QPushButton("应用选择")
        ok.setObjectName("dialogPrimary")
        actions.addWidget(cancel)
        actions.addWidget(ok)
        root.addSpacing(8)
        root.addLayout(actions)
        cancel.clicked.connect(dialog.reject)
        ok.clicked.connect(dialog.accept)
        if dialog.exec_() != QDialog.Accepted:
            return None
        selected = [eid for eid in ENGINE_ORDER if boxes[eid].isChecked()]
        return selected


def create_main_window(initial_image: str | None = None, settings: dict | None = None, *, show: bool = True):
    from PyQt5.QtCore import QSize, Qt, QTimer, QUrl, pyqtSignal
    from PyQt5.QtGui import QDesktopServices, QKeySequence, QPixmap
    from PyQt5.QtWidgets import (
        QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel,
        QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea,
        QShortcut, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
    )

    DropZone = _make_drop_zone()
    ScoreDial = _make_dial()
    EvidenceGraph = _make_evidence_graph()

    class MainWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self.settings = settings or load_settings()
            self.current_image: str | None = None
            self.image_info = None
            self.current_report: dict | None = None
            self.worker = None
            self.selected_preset = "balanced"
            self.engine_ids = list(PRESETS["balanced"])
            self._finished_events = 0
            self._state = "idle"
            self._export_dir: Path | None = None
            self.setWindowTitle("AIDetector · 图像真伪证据台")
            self.setWindowIcon(make_app_icon())
            self.resize(1300, 850)
            self.setMinimumSize(1120, 735)
            central = QWidget()
            central.setObjectName("central")
            self.setCentralWidget(central)
            root = QHBoxLayout(central)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)
            self._build_sidebar(root)
            self._build_main(root)
            self._select_preset("balanced", announce=False)
            self._apply_initial_state()
            for key, slot in (("Ctrl+O", self._choose_image), ("Ctrl+Return", self._start_analysis), ("Ctrl+Enter", self._start_analysis)):
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.activated.connect(slot)
            if initial_image:
                QTimer.singleShot(0, lambda: self.load_image(initial_image))

        # ------------------------------------------------------------------ UI
        def _build_sidebar(self, root: QHBoxLayout) -> None:
            sidebar = QWidget()
            sidebar.setObjectName("sidebar")
            sidebar.setFixedWidth(350)
            outer = QVBoxLayout(sidebar)
            outer.setContentsMargins(26, 27, 26, 21)
            outer.setSpacing(0)
            brand_row = QHBoxLayout()
            brand_row.setSpacing(11)
            mark = QLabel("A")
            mark.setObjectName("brandMark")
            mark.setFixedSize(43, 43)
            mark.setAlignment(Qt.AlignCenter)
            brand_text = QVBoxLayout()
            brand_text.setSpacing(0)
            brand_text.addWidget(_label("AIDetector", "brandName"))
            brand_text.addWidget(_label("IMAGE GENERATION FORENSICS", "brandSub"))
            brand_row.addWidget(mark)
            brand_row.addLayout(brand_text, 1)
            outer.addLayout(brand_row)
            outer.addSpacing(14)
            pill_row = QHBoxLayout()
            pill_row.addWidget(_label(f"LOCAL LAB  ·  v{__version__}", "editionPill"))
            pill_row.addStretch(1)
            outer.addLayout(pill_row)
            outer.addSpacing(25)

            outer.addWidget(_label("待检样本  /  EVIDENCE", "sideSection"))
            outer.addSpacing(8)
            self.drop_zone = DropZone()
            drop_layout = QVBoxLayout(self.drop_zone)
            drop_layout.setContentsMargins(12, 12, 12, 12)
            drop_layout.setSpacing(0)
            drop_layout.setAlignment(Qt.AlignCenter)
            self.drop_placeholder = QWidget()
            ph_layout = QVBoxLayout(self.drop_placeholder)
            ph_layout.setContentsMargins(0, 0, 0, 0)
            ph_layout.setSpacing(2)
            ph_layout.setAlignment(Qt.AlignCenter)
            plus = QLabel("＋")
            plus.setObjectName("dropPlus")
            plus.setAlignment(Qt.AlignCenter)
            ph_layout.addWidget(plus)
            title = _label("拖入图片，或点击选择", "dropTitle")
            title.setAlignment(Qt.AlignCenter)
            ph_layout.addWidget(title)
            hint = _label("JPG · PNG · WEBP · ≤ 60 MB", "dropHint")
            hint.setAlignment(Qt.AlignCenter)
            ph_layout.addWidget(hint)
            drop_layout.addWidget(self.drop_placeholder)
            self.preview_label = QLabel()
            self.preview_label.setAlignment(Qt.AlignCenter)
            self.preview_label.setStyleSheet("background: transparent;")
            self.preview_label.hide()
            drop_layout.addWidget(self.preview_label)
            outer.addWidget(self.drop_zone)
            self.drop_zone.clicked.connect(self._choose_image)
            self.drop_zone.fileDropped.connect(self.load_image)
            outer.addSpacing(9)
            self.file_title = _label("尚未选择图片", "fileTitle")
            self.file_meta = _label("支持常见栅格图片；不会修改原文件", "fileMeta")
            outer.addWidget(self.file_title)
            outer.addWidget(self.file_meta)
            outer.addSpacing(21)

            outer.addWidget(_label("检测方案  /  MODE", "sideSection"))
            outer.addSpacing(8)
            preset_row = QHBoxLayout()
            preset_row.setSpacing(7)
            self.preset_group = QButtonGroup(self)
            self.preset_group.setExclusive(True)
            self.preset_buttons: dict[str, QPushButton] = {}
            for mode, label in (("offline", "离线"), ("balanced", "均衡"), ("deep", "深度")):
                button = QPushButton(label)
                button.setObjectName("presetButton")
                button.setCheckable(True)
                button.setCursor(Qt.PointingHandCursor)
                button.clicked.connect(lambda checked=False, m=mode: self._select_preset(m))
                self.preset_group.addButton(button)
                self.preset_buttons[mode] = button
                preset_row.addWidget(button)
            outer.addLayout(preset_row)
            outer.addSpacing(8)
            self.preset_hint = _label("", "presetHint", wrap=True)
            outer.addWidget(self.preset_hint)
            outer.addSpacing(9)
            custom_row = QHBoxLayout()
            self.custom_button = QPushButton("自定义引擎  ›")
            self.custom_button.setObjectName("ghostButton")
            self.custom_button.setCursor(Qt.PointingHandCursor)
            self.custom_button.clicked.connect(self._customize_engines)
            self.selected_count = _label("", "selectedCount")
            self.selected_count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            custom_row.addWidget(self.custom_button)
            custom_row.addWidget(self.selected_count, 1)
            outer.addLayout(custom_row)
            outer.addSpacing(16)

            self.analyze_button = QPushButton("开始检测    →")
            self.analyze_button.setObjectName("primary")
            self.analyze_button.setCursor(Qt.PointingHandCursor)
            self.analyze_button.clicked.connect(self._start_analysis)
            outer.addWidget(self.analyze_button)
            outer.addSpacing(9)
            self.status_label = _label("等待一张图片", "statusLabel", wrap=True)
            outer.addWidget(self.status_label)
            outer.addSpacing(8)
            self.progress_bar = QProgressBar()
            self.progress_bar.setObjectName("progressBar")
            self.progress_bar.setTextVisible(False)
            self.progress_bar.setFixedHeight(5)
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
            self.progress_bar.hide()
            outer.addWidget(self.progress_bar)
            outer.addStretch(1)

            privacy = QFrame()
            privacy.setObjectName("privacyCard")
            pl = QVBoxLayout(privacy)
            pl.setContentsMargins(13, 11, 13, 11)
            pl.setSpacing(4)
            pl.addWidget(_label("隐私与联网", "privacyTitle"))
            body = _label(
                "离线模式和元数据解析不联网。均衡 / 深度会把图片发送给 WasItAI、Illuminarty、isGenAI、3 个 HF Space 及所选视觉 API；API Key 不会发给这些网站。",
                "privacyBody", wrap=True,
            )
            pl.addWidget(body)
            outer.addWidget(privacy)
            outer.addSpacing(9)
            outer.addWidget(_label("结果是概率性筛查，不是来源鉴定或法律结论。", "privacyBody"))
            root.addWidget(sidebar)

        def _build_main(self, root: QHBoxLayout) -> None:
            main = QWidget()
            main.setObjectName("mainPane")
            outer = QVBoxLayout(main)
            outer.setContentsMargins(34, 27, 30, 18)
            outer.setSpacing(0)
            top = QHBoxLayout()
            top.setSpacing(12)
            title_col = QVBoxLayout()
            title_col.setSpacing(0)
            title_col.addWidget(_label("DETECTION BRIEF", "pageSub"))
            title_col.addWidget(_label("检测结果", "pageTitle"))
            top.addLayout(title_col)
            top.addStretch(1)
            self.run_meta = _label("尚未检测", "runMeta")
            self.run_meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            top.addWidget(self.run_meta)
            self.export_button = QPushButton("导出报告")
            self.export_button.setObjectName("exportButton")
            self.export_button.setCursor(Qt.PointingHandCursor)
            self.export_button.clicked.connect(self._export_report)
            self.export_button.setEnabled(False)
            top.addWidget(self.export_button)
            outer.addLayout(top)
            outer.addSpacing(16)
            self.stack = QStackedWidget()
            self.stack.addWidget(self._build_idle_page())
            self.stack.addWidget(self._build_result_page())
            outer.addWidget(self.stack, 1)
            root.addWidget(main, 1)

        def _build_idle_page(self) -> QWidget:
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(6, 6, 12, 6)
            layout.addStretch(2)
            kicker = _label("FOUR LENSES  ·  ONE READING", "sectionKicker")
            kicker.setAlignment(Qt.AlignCenter)
            layout.addWidget(kicker)
            layout.addSpacing(7)
            graph = EvidenceGraph()
            layout.addWidget(graph)
            layout.addSpacing(4)
            title = _label("把图片交给四种证据视角", "idleTitle")
            title.setAlignment(Qt.AlignCenter)
            layout.addWidget(title)
            layout.addSpacing(8)
            body = _label(
                "元数据、像素模型、在线检测器与视觉专家各自给出信号。\nAIDetector 分开记录它们，再在不确定性中综合判断。",
                "idleBody", wrap=True,
            )
            body.setAlignment(Qt.AlignCenter)
            layout.addWidget(body)
            layout.addSpacing(22)
            hint_row = QHBoxLayout()
            hint_row.setSpacing(10)
            for index, title_text, body_text in IDLE_HINTS:
                card = QFrame()
                card.setObjectName("hintCard")
                cl = QVBoxLayout(card)
                cl.setContentsMargins(14, 12, 14, 13)
                cl.setSpacing(3)
                cl.addWidget(_label(index, "hintIndex"))
                cl.addWidget(_label(title_text, "hintTitle"))
                body_label = _label(body_text, "hintBody", wrap=True)
                body_label.setMinimumHeight(48)
                cl.addWidget(body_label)
                hint_row.addWidget(card, 1)
            layout.addLayout(hint_row)
            layout.addSpacing(13)
            tip = _label("提示：拖入图片  ·  Ctrl+O 选择文件  ·  Ctrl+Enter 开始检测", "idleTip")
            tip.setAlignment(Qt.AlignCenter)
            layout.addWidget(tip)
            layout.addStretch(3)
            return page

        def _build_result_page(self) -> QWidget:
            scroll = QScrollArea()
            scroll.setObjectName("resultScroll")
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setFrameShape(QFrame.NoFrame)
            content = QWidget()
            content.setObjectName("scrollContent")
            layout = QVBoxLayout(content)
            layout.setContentsMargins(0, 2, 10, 0)
            layout.setSpacing(16)

            hero = QFrame()
            hero.setObjectName("heroCard")
            hero.setMinimumHeight(275)
            hl = QHBoxLayout(hero)
            hl.setContentsMargins(12, 12, 26, 14)
            hl.setSpacing(5)
            self.score_dial = ScoreDial()
            hl.addWidget(self.score_dial)
            text_col = QVBoxLayout()
            text_col.setContentsMargins(0, 20, 0, 12)
            text_col.setSpacing(0)
            text_col.addWidget(_label("综合判定  /  ASSESSMENT", "heroKicker"))
            text_col.addSpacing(7)
            self.verdict_label = QLabel("")
            self.verdict_label.setObjectName("verdictLabel")
            self.verdict_label.setWordWrap(True)
            self.verdict_label.setStyleSheet("color: #F3F1E8; font-family: Georgia, 'Songti SC', serif; font-size: 29px; font-weight: 700;")
            text_col.addWidget(self.verdict_label)
            text_col.addSpacing(9)
            self.summary_label = _label("", "summaryLabel", wrap=True, plain=True)
            self.summary_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            self.summary_label.setMinimumHeight(57)
            text_col.addWidget(self.summary_label)
            text_col.addSpacing(11)
            chip_row = QHBoxLayout()
            chip_row.setSpacing(7)
            self.conf_chip = _label("", "confChip")
            self.engine_chip = _label("", "engineChip")
            self.partial_chip = _label("", "partialChip")
            chip_row.addWidget(self.conf_chip)
            chip_row.addWidget(self.engine_chip)
            chip_row.addWidget(self.partial_chip)
            chip_row.addStretch(1)
            text_col.addLayout(chip_row)
            text_col.addStretch(1)
            text_col.addWidget(_label("加权指数不是经过独立验证的作者概率；请同时阅读分歧与不确定性提示。", "heroFoot", wrap=True))
            hl.addLayout(text_col, 1)
            layout.addWidget(hero)

            section_head = QHBoxLayout()
            left = QVBoxLayout()
            left.setSpacing(0)
            left.addWidget(_label("EVIDENCE FAMILIES", "sectionKicker"))
            left.addWidget(_label("证据构成", "sectionTitle"))
            section_head.addLayout(left)
            section_head.addStretch(1)
            section_head.addWidget(_label("组内加权 → 组间归一 → 综合指数", "sectionNote"))
            layout.addSpacing(2)
            layout.addLayout(section_head)
            self.groups_row = QHBoxLayout()
            self.groups_row.setSpacing(10)
            layout.addLayout(self.groups_row)
            layout.addSpacing(3)

            engines_head = QHBoxLayout()
            eleft = QVBoxLayout()
            eleft.setSpacing(0)
            eleft.addWidget(_label("EVIDENCE CHAIN", "sectionKicker"))
            eleft.addWidget(_label("引擎证据链", "sectionTitle"))
            engines_head.addLayout(eleft)
            engines_head.addStretch(1)
            engines_head.addWidget(_label("失败或未启用的来源不会填入 0 分", "sectionNote"))
            layout.addSpacing(2)
            layout.addLayout(engines_head)
            self.engine_list = QVBoxLayout()
            self.engine_list.setSpacing(9)
            layout.addLayout(self.engine_list)
            layout.addSpacing(3)
            layout.addWidget(_label(
                "解读提示：元数据是文件自述而非事实；相机 EXIF 可被复制，AI 来源标记也可能被写入或伪造。缺少 AI 证据不等于真实拍摄，真实照片也可能被局部 AI 编辑。",
                "footnote", wrap=True,
            ))
            layout.addStretch(1)
            scroll.setWidget(content)
            self.result_scroll = scroll
            self.result_content = content
            return scroll

        # ------------------------------------------------------------- actions
        def _apply_initial_state(self) -> None:
            self.stack.setCurrentIndex(0)
            self.export_button.setEnabled(False)

        def _choose_image(self) -> None:
            start_dir = str(Path(self.current_image).parent) if self.current_image else str(Path.home())
            path, _ = QFileDialog.getOpenFileName(
                self, "选择待检测图片", start_dir,
                "图片文件 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.gif);;所有文件 (*)",
            )
            if path:
                self.load_image(path)

        def load_image(self, path: str) -> bool:
            if self.worker is not None and self.worker.isRunning():
                return False
            try:
                info = load_image_info(path)
                preview_bytes = to_jpeg(info, max_side=360, quality=82)
            except AIDetectorError as exc:
                self.status_label.setText(exc.message)
                QMessageBox.warning(self, "无法使用这张图片", exc.message)
                return False
            pixmap = QPixmap()
            if not pixmap.loadFromData(preview_bytes):
                self.status_label.setText("图片预览解码失败。")
                return False
            self.current_image = str(Path(path).resolve())
            self.image_info = info
            self.current_report = None
            self.preview_label.setPixmap(pixmap.scaled(QSize(286, 164), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self.preview_label.show()
            self.drop_placeholder.hide()
            self.file_title.setText(info.filename if len(info.filename) <= 32 else info.filename[:29] + "…")
            self.file_title.setToolTip(info.filename)
            self.file_meta.setText(f"{info.width} × {info.height}  ·  {info.format}  ·  {info.size_bytes / 1048576:.2f} MB")
            self.status_label.setText("图片已就绪 · Ctrl+Enter 开始检测")
            self.run_meta.setText("尚未检测")
            self.stack.setCurrentIndex(0)
            self.export_button.setEnabled(False)
            return True

        def _select_preset(self, mode: str, announce: bool = True) -> None:
            if self.worker is not None and self.worker.isRunning():
                return
            self.selected_preset = mode
            self.engine_ids = list(PRESETS[mode])
            self.preset_buttons[mode].setChecked(True)
            def model_name(slot: str) -> str:
                cfg = self.settings.get("vision_models", {}).get(slot, {})
                return str(cfg.get("model") or cfg.get("label") or slot)

            hints = {
                "offline": "仅本机元数据 + 两个 ONNX 模型，不上传图片。\n首次加载模型约 3–5 秒，随后通常不到 2 秒。",
                "balanced": f"本地 + 6 家在线 + 初筛({model_name('screening')}) + 轻量视觉({model_name('light')})。\n离线结果先显示，其余返回后自动更新。",
                "deep": f"均衡全部 + 旗舰精查({model_name('flagship')})。\n更深入的旗舰排查；多一份 API 成本与等待时间。",
            }
            self.preset_hint.setText(hints[mode])
            self._update_selected_count()
            if announce:
                self.status_label.setText("检测方案已切换为「" + PRESET_LABELS.get(mode, mode) + "」")

        def _update_selected_count(self) -> None:
            self.selected_count.setText(f"{len(self.engine_ids)} / {len(ENGINE_ORDER)}  已选")

        def _customize_engines(self) -> None:
            if self.worker is not None and self.worker.isRunning():
                return
            selected = EngineDialog.select(self, self.engine_ids)
            if selected is None:
                return
            if not selected:
                QMessageBox.information(self, "至少保留一个来源", "请至少勾选一个检测引擎。")
                return
            self.engine_ids = selected
            matched = None
            for mode, preset_ids in PRESETS.items():
                if set(preset_ids) == set(selected):
                    matched = mode
                    break
            if matched:
                self._select_preset(matched, announce=False)
            else:
                self.selected_preset = "custom"
                for button in self.preset_buttons.values():
                    button.setChecked(False)
                self.preset_group.setExclusive(False)
                for button in self.preset_buttons.values():
                    button.setChecked(False)
                self.preset_group.setExclusive(True)
                offline_only = not any(eid in REMOTE_ENGINES for eid in selected)
                self.preset_hint.setText(
                    ("自定义 · 仅本地来源，不会上传图片。" if offline_only else "自定义 · 包含联网来源；图片会发送给选中的在线服务或 API。")
                )
                self._update_selected_count()
                self.status_label.setText("检测方案已切换为自定义")

        def _set_busy(self, busy: bool) -> None:
            self.analyze_button.setEnabled(not busy)
            self.custom_button.setEnabled(not busy)
            for button in self.preset_buttons.values():
                button.setEnabled(not busy)
            self.analyze_button.setText("正在并行取证…" if busy else "开始检测    →")

        def _start_analysis(self) -> None:
            if self.worker is not None and self.worker.isRunning():
                return
            if not self.current_image:
                self.status_label.setText("请先选择一张图片。")
                QMessageBox.information(self, "还没有图片", "请先拖入或选择一张待检测图片。")
                return
            mode = self.selected_preset
            engine_ids = None if mode in PRESETS else list(self.engine_ids)
            if mode not in PRESETS:
                mode = "custom"
            self.current_report = None
            self.export_button.setEnabled(False)
            self._finished_events = 0
            total = len(self.engine_ids)
            self.progress_bar.setRange(0, max(1, total))
            self.progress_bar.setValue(0)
            self.progress_bar.show()
            self.status_label.setText("正在启动检测…")
            self.run_meta.setText("检测进行中…")
            self._set_busy(True)
            self._state = "running"
            worker = AnalysisWorker.create(self.current_image, self.settings, mode, engine_ids)
            self.worker = worker
            worker.event.connect(self._on_worker_event)
            worker.finished_report.connect(self._on_report_ready)
            worker.failed.connect(self._on_worker_failed)
            worker.finished.connect(self._on_worker_finished)
            worker.start()

        def _on_worker_event(self, event: dict) -> None:
            event_type = event.get("type")
            if event_type == "partial_report":
                self._on_partial_report(event.get("report"))
                return
            if event_type != "engine_finished":
                return
            self._finished_events = max(self._finished_events + 1, int(event.get("completed", 0) or 0))
            total = max(1, int(event.get("total", len(self.engine_ids))))
            self.progress_bar.setValue(self._finished_events)
            name = event.get("name", event.get("engine", ""))
            if self.stack.currentIndex() == 0:
                self.status_label.setText(f"已完成 {self._finished_events} / {total} · {name}")

        def _on_partial_report(self, report: dict | None) -> None:
            if not isinstance(report, dict) or self._state != "running":
                return
            progress = report.get("progress") or {}
            if not progress.get("in_progress"):
                return
            completed = int(progress.get("completed", 0) or 0)
            total = max(1, int(progress.get("total", len(self.engine_ids)) or len(self.engine_ids)))
            self.progress_bar.setValue(max(self.progress_bar.value(), completed))
            self.current_report = report
            self._render_report(report)
            self.status_label.setText(
                f"阶段结果已更新 · {completed}/{total} 已完成 · 其余来源返回后自动刷新…"
            )

        def _on_report_ready(self, report: dict) -> None:
            self.current_report = report
            self._render_report(report)
            self._state = "complete"
            self.progress_bar.hide()
            self._set_busy(False)
            self.export_button.setEnabled(True)
            count = report.get("assessment", {}).get("informative_engines", 0)
            self.status_label.setText(
                f"检测完成 · {count} 个有效来源" + (" · 部分来源不可用" if report.get("partial") else "")
            )

        def _on_worker_failed(self, code: str, message: str) -> None:
            self._state = "failed"
            self.progress_bar.hide()
            self._set_busy(False)
            self.run_meta.setText("检测未完成")
            self.status_label.setText("检测失败：" + message)
            QMessageBox.warning(self, "检测未完成", f"[{code}] {message}")

        def _on_worker_finished(self) -> None:
            worker = self.worker
            self.worker = None
            if worker is not None:
                worker.deleteLater()
            if self.current_report is not None and self._state == "complete":
                self._export_dir = None

        # -------------------------------------------------------------- render
        def _render_report(self, report: dict) -> None:
            was_results = self.stack.currentIndex() == 1
            old_scroll = self.result_scroll.verticalScrollBar().value() if was_results else 0
            a = report["assessment"]
            tone = a.get("tone", "neutral")
            p = a.get("ai_probability")
            self.score_dial.set_score(p, tone)
            self.verdict_label.setText(a.get("verdict_label", "—"))
            color = {"ai": "#FFC0A2", "warn": "#FFE0A9", "human": "#BCECD1", "neutral": "#F3F1E8"}.get(tone, "#F3F1E8")
            self.verdict_label.setStyleSheet(
                "color: " + color + "; font-family: Georgia, 'Songti SC', serif; font-size: 29px; font-weight: 700; background: transparent;"
            )
            self.summary_label.setText(a.get("summary", ""))
            self.conf_chip.setText("◆ 证据一致性 · " + a.get("confidence_label", "—"))
            self.engine_chip.setText(
                f"有效来源 {a.get('informative_engines', 0)} / {a.get('requested_engines', 0)}"
            )
            progress = report.get("progress") or {}
            in_progress = bool(report.get("provisional") or a.get("in_progress") or progress.get("in_progress"))
            if in_progress:
                completed = int(progress.get("completed", a.get("completed_engines", 0)) or 0)
                total = int(progress.get("total", a.get("requested_engines", 1)) or 1)
                self.partial_chip.setText(f"◌ 阶段结果 · 已完成 {completed}/{total} · 自动更新中")
                self.partial_chip.show()
            elif a.get("partial"):
                self.partial_chip.setText(f"! {a.get('failed_engines', 0)} 个来源不可用 · 部分结果")
                self.partial_chip.show()
            else:
                self.partial_chip.hide()
            tool = report.get("tool", {})
            mode_label = tool.get("mode_label", tool.get("mode", "自定义"))
            if in_progress:
                completed = int(progress.get("completed", a.get("completed_engines", 0)) or 0)
                total = int(progress.get("total", a.get("requested_engines", 1)) or 1)
                self.run_meta.setText(f"{mode_label} · 阶段性结果 {completed}/{total} · {report.get('duration_ms', 0) / 1000:.1f} 秒")
            else:
                self.run_meta.setText(f"{mode_label} · {report.get('duration_ms', 0) / 1000:.1f} 秒")
            self._render_groups(report)
            self._render_engines(report)
            self.stack.setCurrentIndex(1)
            if not was_results:
                self.result_scroll.verticalScrollBar().setValue(0)
            else:
                # Keep the user's reading position across streaming updates.
                QTimer.singleShot(
                    0,
                    lambda target=old_scroll: self.result_scroll.verticalScrollBar().setValue(
                        min(target, self.result_scroll.verticalScrollBar().maximum())
                    ),
                )

        def _render_groups(self, report: dict) -> None:
            _clear_layout(self.groups_row)
            groups = report.get("aggregation", {}).get("groups", {})
            tone = report.get("assessment", {}).get("tone", "neutral")
            accent = {"ai": COLORS["orange"], "warn": COLORS["amber"], "human": COLORS["teal"], "neutral": "#9C885B"}.get(tone, "#9C885B")
            for gid in GROUP_ORDER:
                group = groups.get(gid, {})
                card = QFrame()
                card.setObjectName("groupCard")
                card.setMinimumHeight(111)
                cl = QVBoxLayout(card)
                cl.setContentsMargins(12, 10, 12, 10)
                cl.setSpacing(3)
                top = QHBoxLayout()
                top.setSpacing(4)
                title = _label(GROUP_LABELS.get(gid, gid), "groupTitle")
                value = _label("", "groupValue")
                value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                top.addWidget(title)
                top.addWidget(value, 1)
                cl.addLayout(top)
                bar = QProgressBar()
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setRange(0, 100)
                bar.setStyleSheet(
                    "QProgressBar { background:#E8E2D6; border:none; border-radius:3px; } "
                    f"QProgressBar::chunk {{ background:{accent if group.get('available') else '#CFC8BA'}; border-radius:3px; }}"
                )
                cl.addWidget(bar)
                note = _label("", "groupNote")
                cl.addWidget(note)
                if group.get("available") and group.get("probability") is not None:
                    gp = float(group["probability"])
                    value.setText(f"{gp * 100:.0f}%")
                    value.setStyleSheet(f"color: {accent}; background: transparent;")
                    bar.setValue(int(round(gp * 100)))
                    note.setText(f"占有效权重 {round((group.get('normalized_weight') or 0) * 100)}% · 基础 {round(GROUP_BASE_WEIGHTS.get(gid, 0) * 100)}%")
                else:
                    value.setText("—")
                    value.setStyleSheet("color: #A8AEA5; background: transparent;")
                    bar.setValue(0)
                    note.setText("本次无可用信号")
                self.groups_row.addWidget(card, 1)

        def _render_engines(self, report: dict) -> None:
            _clear_layout(self.engine_list)
            for engine in report.get("engines", []):
                if engine.get("status") == "skipped":
                    continue
                self.engine_list.addWidget(self._engine_card(engine))

        def _engine_card(self, engine: dict) -> QFrame:
            status = engine.get("status")
            ok = status == "ok"
            pending = status == "pending"
            p = engine.get("ai_probability") if ok else None
            card = QFrame()
            card.setObjectName("engineCard" if ok else "engineCardPending" if pending else "engineCardError")
            root = QVBoxLayout(card)
            root.setContentsMargins(16, 13, 16, 12)
            root.setSpacing(5)
            head = QHBoxLayout()
            head.setSpacing(9)
            dot_color = "#2D9B83" if ok else "#C58A36" if pending else "#D25B3B"
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {dot_color}; font-size: 11px; background: transparent;")
            dot.setFixedWidth(12)
            head.addWidget(dot, 0, Qt.AlignTop)
            left = QVBoxLayout()
            left.setSpacing(0)
            eyebrow = f"{CATEGORY_LABELS.get(engine.get('category', ''), '')}  ·  {str(engine.get('id', '')).upper()}"
            left.addWidget(_label(eyebrow, "engineEyebrow"))
            left.addWidget(_label(engine.get("name", ""), "engineName"))
            head.addLayout(left, 1)
            right = QVBoxLayout()
            right.setSpacing(1)
            score_label = QLabel()
            score_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if ok and p is not None:
                pf = float(p)
                bg, fg = ("#FBE7DE", "#B34C2C") if pf >= 0.65 else ("#E6F3ED", "#176B59") if pf <= 0.35 else ("#EFE9DA", "#7B6B47")
                score_label.setText(f"{pf * 100:.1f}%")
                score_label.setStyleSheet(f"background: {bg}; color: {fg}; border-radius: 9px; padding: 4px 10px; font-family: Georgia, serif; font-size: 17px; font-weight: 700;")
            elif ok:
                score_label.setText("中性")
                score_label.setStyleSheet("background: #EFE9DA; color: #7B6B47; border-radius: 9px; padding: 4px 11px; font-size: 12px; font-weight: 600;")
            elif pending:
                score_label.setText("等待中")
                score_label.setStyleSheet("background: #F5E7C8; color: #8B5D22; border-radius: 9px; padding: 4px 11px; font-size: 12px; font-weight: 600;")
            else:
                score_label.setText("不可用")
                score_label.setStyleSheet("background: #FBE3D7; color: #A6472A; border-radius: 9px; padding: 4px 10px; font-size: 12px; font-weight: 600;")
            right.addWidget(score_label, 0, Qt.AlignRight)
            latency = QLabel("…" if pending else f"{float(engine.get('latency_ms', 0) or 0) / 1000:.2f}s")
            latency.setStyleSheet("color:#829188; font-size:10px; background:transparent;")
            latency.setAlignment(Qt.AlignRight)
            right.addWidget(latency)
            head.addLayout(right)
            root.addLayout(head)
            summary = _label(engine.get("summary", ""), "engineSummary", wrap=True, plain=True)
            summary.setContentsMargins(21, 0, 0, 0)
            root.addWidget(summary)
            if pending:
                meta_label = _label("尚未计入综合评分 · 返回后自动重算", "engineMeta")
                meta_label.setContentsMargins(21, 1, 0, 0)
                root.addWidget(meta_label)
            elif not ok:
                error = engine.get("error") or {}
                detail_text = str(error.get("message", "该来源不可用。"))
                if error.get("detail"):
                    detail_text += "\n" + str(error.get("detail"))[:260]
                err_label = _label(detail_text, "engineAlt", wrap=True, plain=True)
                err_label.setContentsMargins(21, 0, 0, 0)
                err_label.setStyleSheet("color:#A75537; font-size:11px; background:transparent;")
                root.addWidget(err_label)
            else:
                details = engine.get("details") if isinstance(engine.get("details"), dict) else {}
                findings = details.get("findings")
                if isinstance(findings, list) and findings:
                    text = "\n".join("•  " + str(item) for item in findings[:4])
                    find_label = _label(text, "engineFindings", wrap=True, plain=True)
                    find_label.setContentsMargins(21, 2, 0, 0)
                    root.addWidget(find_label)
                alt = details.get("alternative_explanation")
                if alt:
                    alt_label = _label("替代解释：" + str(alt), "engineAlt", wrap=True, plain=True)
                    alt_label.setContentsMargins(21, 0, 0, 0)
                    root.addWidget(alt_label)
                if engine.get("id") == "metadata":
                    c2pa_fields = (details.get("fields") or {}).get("c2pa") if isinstance(details.get("fields"), dict) else None
                    c2pa_lines = c2pa_display_lines(c2pa_fields)
                    if c2pa_lines:
                        c2pa_label = _label("\n".join(c2pa_lines), "engineC2pa", wrap=True, plain=True)
                        c2pa_label.setStyleSheet(
                            "color:#31544A; font-size:11px; background:#EEF4EE; border:1px solid #D4E1D5; border-radius:8px; padding:8px 10px;"
                        )
                        root.addWidget(c2pa_label)
                fusion = engine.get("fusion") or {}
                if engine.get("id") == "metadata" and not fusion.get("available"):
                    meta_text = "中性元数据 · 不参与加权"
                elif fusion.get("available"):
                    meta_text = f"融合贡献：有效 · 温控 logit {float(fusion.get('logit_used') or 0):+.2f}"
                    if engine.get("id") != "metadata":
                        meta_text += f" · 源权重 {float(fusion.get('weight') or 0):.2f}"
                else:
                    meta_text = "未参与综合评分"
                meta_label = _label(meta_text, "engineMeta")
                meta_label.setContentsMargins(21, 1, 0, 0)
                root.addWidget(meta_label)
            return card

        # -------------------------------------------------------------- export
        def _export_report(self) -> None:
            if not self.current_report or not self.current_image:
                return
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            start = self._export_dir or (APP_ROOT / "reports")
            start.mkdir(parents=True, exist_ok=True)
            stem = Path(self.current_image).stem
            safe_stem = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in stem)[:55] or "image"
            suggested = str(start / f"{safe_stem}-{timestamp}.json")
            path, _ = QFileDialog.getSaveFileName(self, "导出 JSON + HTML 报告", suggested, "JSON 报告 (*.json)")
            if not path:
                return
            json_path = Path(path)
            # Keep the HTML sibling from ever colliding with the JSON target if
            # the user typed an .html/.txt extension into the save dialog.
            if json_path.suffix.lower() != ".json":
                json_path = json_path.with_suffix(".json")
            self._export_dir = json_path.parent
            try:
                saved_json, saved_html = save_report(
                    self.current_report, json_path, html_path=json_path.with_suffix(".html"), image_path=self.current_image
                )
            except Exception as exc:
                QMessageBox.warning(self, "导出失败", f"无法写入报告：{exc}")
                return
            box = QMessageBox(self)
            box.setWindowTitle("报告已导出")
            box.setIcon(QMessageBox.Information)
            box.setText("JSON 与自包含 HTML 报告已保存。")
            box.setInformativeText(f"{saved_json}\n{saved_html}")
            open_button = box.addButton("打开 HTML 报告", QMessageBox.AcceptRole)
            box.addButton("关闭", QMessageBox.RejectRole)
            box.exec_()
            if box.clickedButton() is open_button and saved_html:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved_html)))

        def closeEvent(self, event) -> None:
            if self.worker is not None and self.worker.isRunning():
                QMessageBox.information(self, "检测仍在进行", "请等待当前检测完成后再关闭窗口，通常只需几十秒。")
                event.ignore()
                return
            event.accept()

    window = MainWindow()
    if show:
        window.show()
    return window


def launch_gui(initial_image: str | None = None) -> int:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AIDetector.LocalForensics")
        except Exception:
            pass
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("AIDetector")
    app.setApplicationDisplayName("AIDetector · 图像真伪证据台")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(build_stylesheet())
    window = create_main_window(initial_image=None, show=True)
    window.setWindowIcon(make_app_icon())
    if initial_image:
        QTimer.singleShot(0, lambda: window.load_image(initial_image))
    return app.exec_()
