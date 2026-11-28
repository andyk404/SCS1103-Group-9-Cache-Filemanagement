"""
CacheLab: FIFO vs LRU Cache Replacement Simulator
-------------------------------------------------
Requirements:
    pip install PySide6

Run:
    python cachelab.py

Features:
- FIFO and LRU simulations using the same request trace.
- Synthetic workloads: Zipfian, uniform, sequential, cyclic and locality-based.
- Import a trace from CSV or TXT (one block identifier per line, or comma-separated).
- Configurable trace length, working-set size, random seed and cache fractions.
- Hit/miss/eviction counts, hit and miss ratios, runtime measurements.
- Results table, custom hit-rate chart, and CSV export.
- Simulation runs in a worker thread so the GUI remains responsive.
"""

from __future__ import annotations

import csv
import math
import random
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QDoubleSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView, QSizePolicy
)


APP_STYLE = """
QWidget {
    background: #101722;
    color: #e8eef7;
    font-family: "Segoe UI";
    font-size: 10pt;
}
QMainWindow { background: #101722; }
QFrame#Panel, QGroupBox {
    background: #182333;
    border: 1px solid #2a3a50;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #b8c9df;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
QLabel#Title { font-size: 23pt; font-weight: 700; color: #f4f7fb; }
QLabel#Subtitle { color: #91a4bd; font-size: 10pt; }
QLabel#MetricValue { font-size: 19pt; font-weight: 700; color: #70d6c2; }
QLabel#MetricCaption { color: #91a4bd; font-size: 9pt; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #0f1926;
    border: 1px solid #34465e;
    border-radius: 6px;
    padding: 7px;
    min-height: 22px;
    selection-background-color: #247d82;
}
QComboBox QAbstractItemView {
    background: #182333; selection-background-color: #247d82;
}
QPushButton {
    background: #26384d; border: 1px solid #3a506b;
    border-radius: 7px; padding: 9px 14px; font-weight: 600;
}
QPushButton:hover { background: #314a64; }
QPushButton#Primary {
    background: #167d78; border: 1px solid #269b93; color: white;
}
QPushButton#Primary:hover { background: #1b928b; }
QPushButton:disabled { color: #718096; background: #202b39; }
QTableWidget {
    background: #111c2a; alternate-background-color: #172436;
    gridline-color: #2a3a50; border: 1px solid #2a3a50;
    border-radius: 8px;
}
QHeaderView::section {
    background: #223249; color: #b8c9df; padding: 8px;
    border: none; border-right: 1px solid #34465e; font-weight: 600;
}
QProgressBar {
    background: #0f1926; border: 1px solid #34465e;
    border-radius: 5px; text-align: center; min-height: 12px;
}
QProgressBar::chunk { background: #25a99b; border-radius: 4px; }
QCheckBox { spacing: 8px; color: #c6d3e3; }
"""


@dataclass
class SimulationResult:
    policy: str
    capacity: int
    fraction: float
    hits: int
    misses: int
    evictions: int
    elapsed_ms: float
    @property
    def total(self) -> int:
        return self.hits + self.misses
    @property
    def hit_rate(self) -> float:
        return self.hits / self.total if self.total else 0.0
    @property
    def miss_rate(self) -> float:
        return self.misses / self.total if self.total else 0.0


def simulate(requests: Iterable[str], capacity: int, policy: str) -> SimulationResult:
    """Run one cache simulation. Average dictionary operations are O(1)."""
    if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
        raise ValueError("Cache capacity must be a positive integer.")
    if policy not in {"FIFO", "LRU"}:
        raise ValueError("Policy must be FIFO or LRU.")

    cache: OrderedDict[str, None] = OrderedDict()
    hits = misses = evictions = 0
    started = time.perf_counter()

    for block in requests:
        if block in cache:
            hits += 1
            if policy == "LRU":
                cache.move_to_end(block)
        else:
            misses += 1
            if len(cache) >= capacity:
                cache.popitem(last=False)
                evictions += 1
            cache[block] = None

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return SimulationResult(policy, capacity, 0.0, hits, misses, evictions, elapsed_ms)


def generate_trace(kind: str, length: int, working_set: int, seed: int) -> list[str]:
    if length < 1 or working_set < 1:
        raise ValueError("Trace length and working-set size must both be positive.")
    rng = random.Random(seed)
    blocks = [f"block_{i:05d}" for i in range(working_set)]

    if kind == "Uniform random":
        return [rng.choice(blocks) for _ in range(length)]

    if kind == "Zipfian":
        weights = [1.0 / ((i + 1) ** 1.1) for i in range(working_set)]
        return rng.choices(blocks, weights=weights, k=length)

    if kind == "Sequential scan":
        # One-pass scan: every request is a new block, so reuse is deliberately absent.
        return [f"scan_block_{i:08d}" for i in range(length)]

    if kind == "Cyclic working set":
        # Repeatedly cycle through a fixed set; useful for exposing cache thrashing.
        return [blocks[i % working_set] for i in range(length)]

    if kind == "Locality / hot set":
        hot_count = max(1, min(working_set, max(2, working_set // 10)))
        hot = blocks[:hot_count]
        result = []
        for _ in range(length):
            if rng.random() < 0.85:
                result.append(rng.choice(hot))
            else:
                result.append(rng.choice(blocks))
        return result

    raise ValueError(f"Unknown workload: {kind}")


def load_trace(path: str) -> list[str]:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Trace file not found: {path}")
    text = file_path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError("The selected trace file is empty.")

    # Accept one identifier per line, comma-separated text, or CSV.
    values: list[str] = []
    for row in csv.reader(text.splitlines()):
        for item in row:
            value = item.strip()
            if value:
                values.append(value)
    if not values:
        raise ValueError("No block identifiers were found in the file.")
    return values


class MetricCard(QFrame):
    def __init__(self, caption: str, value: str = "—"):
        super().__init__()
        self.setObjectName("Panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        self.value_label = QLabel(value)
        self.value_label.setObjectName("MetricValue")
        self.caption_label = QLabel(caption)
        self.caption_label.setObjectName("MetricCaption")
        layout.addWidget(self.value_label)
        layout.addWidget(self.caption_label)

    def set_value(self, value: str):
        self.value_label.setText(value)


class HitRateChart(QWidget):
    """Small dependency-free chart drawn with QPainter."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(250)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.rows: list[dict] = []

    def set_rows(self, rows: list[dict]):
        self.rows = rows
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(52, 20, -20, -42)
        painter.fillRect(self.rect(), QColor("#182333"))
        painter.setPen(QColor("#91a4bd"))
        painter.setFont(QFont("Segoe UI", 8))
        if not self.rows:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Run an experiment to display hit-rate results")
            return

        # Horizontal grid and percentage labels.
        for pct in (0, 25, 50, 75, 100):
            y = rect.bottom() - rect.height() * pct / 100
            painter.setPen(QPen(QColor("#2b3b50"), 1))
            painter.drawLine(int(rect.left()), int(y), int(rect.right()), int(y))
            painter.setPen(QColor("#91a4bd"))
            painter.drawText(5, int(y + 4), f"{pct}%")

        n = len(self.rows)
        group_w = rect.width() / max(1, n)
        bar_w = min(22, group_w * 0.28)
        for i, row in enumerate(self.rows):
            center = rect.left() + group_w * (i + 0.5)
            for offset, key, color in [
                (-bar_w * 0.65, "fifo", QColor("#e5a84b")),
                (bar_w * 0.65, "lru", QColor("#36c6ad")),
            ]:
                value = max(0.0, min(1.0, row[key]))
                height = rect.height() * value
                x = center + offset - bar_w / 2
                y = rect.bottom() - height
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(color))
                painter.drawRoundedRect(int(x), int(y), int(bar_w), int(height), 4, 4)
            painter.setPen(QColor("#c6d3e3"))
            painter.drawText(
                int(center - group_w / 2), rect.bottom() + 8,
                int(group_w), 22, Qt.AlignmentFlag.AlignHCenter,
                f"{row['fraction'] * 100:g}%"
            )

        painter.setPen(QColor("#e5a84b"))
        painter.drawRect(75, self.height() - 20, 9, 9)
        painter.drawText(89, self.height() - 11, "FIFO")
        painter.setPen(QColor("#36c6ad"))
        painter.drawRect(145, self.height() - 20, 9, 9)
        painter.drawText(159, self.height() - 11, "LRU")


class SimulationWorker(QObject):
    finished = Signal(list, str)
    failed = Signal(str)

    def __init__(self, requests: list[str], fractions: list[float]):
        super().__init__()
        self.requests = requests
        self.fractions = fractions

    @Slot()
    def run(self):
        try:
            unique_count = len(set(self.requests))
            rows = []
            for fraction in self.fractions:
                capacity = max(1, math.ceil(fraction * unique_count))
                fifo = simulate(self.requests, capacity, "FIFO")
                lru = simulate(self.requests, capacity, "LRU")
                fifo.fraction = fraction
                lru.fraction = fraction
                rows.append({
                    "fraction": fraction,
                    "capacity": capacity,
                    "fifo": fifo.hit_rate,
                    "lru": lru.hit_rate,
                    "fifo_result": fifo,
                    "lru_result": lru,
                })
            self.finished.emit(rows, "")
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CacheLab | Replacement Policy Observatory")
        self.resize(1280, 850)
        self.setMinimumSize(1000, 700)
        self.trace: Optional[list[str]] = None
        self.current_requests: list[str] = []
        self.trace_name = "No trace loaded"
        self.last_rows: list[dict] = []
        self.thread: Optional[QThread] = None
        self.worker: Optional[SimulationWorker] = None
        self._build_ui()
        self._update_trace_info()

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("CacheLab")
        title.setObjectName("Title")
        subtitle = QLabel("A cache replacement policy observatory  •  FIFO vs LRU")
        subtitle.setObjectName("Subtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.trace_status = QLabel("NO TRACE")
        self.trace_status.setStyleSheet(
            "background:#26384d;color:#70d6c2;border-radius:8px;padding:9px 13px;font-weight:700;"
        )
        header.addWidget(self.trace_status)
        outer.addLayout(header)

        top = QHBoxLayout()
        controls = QGroupBox("EXPERIMENT CONFIGURATION")
        controls.setMinimumWidth(330)
        controls.setMaximumWidth(390)
        form = QGridLayout(controls)
        form.setVerticalSpacing(10)

        form.addWidget(QLabel("Workload"), 0, 0)
        self.workload = QComboBox()
        self.workload.addItems([
            "Zipfian", "Uniform random", "Sequential scan",
            "Cyclic working set", "Locality / hot set"
        ])
        form.addWidget(self.workload, 0, 1)

        form.addWidget(QLabel("Requests"), 1, 0)
        self.request_count = QSpinBox()
        self.request_count.setRange(100, 2_000_000)
        self.request_count.setSingleStep(10_000)
        self.request_count.setValue(200_000)
        form.addWidget(self.request_count, 1, 1)

        form.addWidget(QLabel("Working-set blocks"), 2, 0)
        self.block_count = QSpinBox()
        self.block_count.setRange(2, 500_000)
        self.block_count.setValue(2_000)
        form.addWidget(self.block_count, 2, 1)

        form.addWidget(QLabel("Random seed"), 3, 0)
        self.seed = QSpinBox()
        self.seed.setRange(0, 2_147_483_647)
        self.seed.setValue(42)
        form.addWidget(self.seed, 3, 1)

        form.addWidget(QLabel("Cache fractions"), 4, 0)
        self.fractions_edit = QLineEdit("1, 2, 5, 10, 20")
        self.fractions_edit.setToolTip("Comma-separated percentages of unique blocks, e.g. 1, 2, 5, 10, 20")
        form.addWidget(self.fractions_edit, 4, 1)

        self.use_loaded = QCheckBox("Use imported trace instead of generating workload")
        form.addWidget(self.use_loaded, 5, 0, 1, 2)

        buttons = QHBoxLayout()
        self.load_button = QPushButton("Import trace")
        self.load_button.clicked.connect(self._load_trace)
        self.run_button = QPushButton("▶  Run experiment")
        self.run_button.setObjectName("Primary")
        self.run_button.clicked.connect(self._run_experiment)
        buttons.addWidget(self.load_button)
        buttons.addWidget(self.run_button)
        form.addLayout(buttons, 6, 0, 1, 2)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        form.addWidget(self.progress, 7, 0, 1, 2)
        top.addWidget(controls)

        right = QVBoxLayout()
        metrics = QGridLayout()
        self.metric_requests = MetricCard("REQUESTS")
        self.metric_unique = MetricCard("UNIQUE BLOCKS")
        self.metric_best = MetricCard("BEST LRU HIT RATE")
        self.metric_gap = MetricCard("LARGEST LRU ADVANTAGE")
        metrics.addWidget(self.metric_requests, 0, 0)
        metrics.addWidget(self.metric_unique, 0, 1)
        metrics.addWidget(self.metric_best, 0, 2)
        metrics.addWidget(self.metric_gap, 0, 3)
        right.addLayout(metrics)

        chart_group = QGroupBox("HIT-RATE COMPARISON")
        chart_layout = QVBoxLayout(chart_group)
        self.chart = HitRateChart()
        chart_layout.addWidget(self.chart)
        right.addWidget(chart_group)
        top.addLayout(right, 1)
        outer.addLayout(top, 3)

        bottom = QGroupBox("EXPERIMENT RESULTS")
        bottom_layout = QVBoxLayout(bottom)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "Cache", "Capacity", "FIFO hit", "LRU hit", "LRU − FIFO",
            "FIFO misses", "LRU misses", "FIFO time", "LRU time"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        bottom_layout.addWidget(self.table)
        footer = QHBoxLayout()
        self.summary = QLabel("Ready. Import a trace or configure a synthetic workload.")
        self.summary.setStyleSheet("color:#91a4bd;")
        footer.addWidget(self.summary, 1)
        self.export_button = QPushButton("Export results CSV")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export_csv)
        footer.addWidget(self.export_button)
        bottom_layout.addLayout(footer)
        outer.addWidget(bottom, 2)

        note = QLabel(
            "Method note: cache capacity is calculated as a percentage of the number of unique blocks "
            "in the selected trace. Both policies receive the exact same request sequence."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#71869f;font-size:9pt;padding-left:3px;")
        outer.addWidget(note)

    def _update_trace_info(self):
        if self.trace is None:
            self.trace_status.setText("SYNTHETIC MODE")
        else:
            self.trace_status.setText(f"TRACE LOADED  •  {len(self.trace):,} REQUESTS")

    def _load_trace(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import request trace", "", "Trace files (*.csv *.txt);;All files (*)"
        )
        if not path:
            return
        try:
            loaded = load_trace(path)
            self.trace = loaded
            self.trace_name = Path(path).name
            self.use_loaded.setChecked(True)
            self._update_trace_info()
            self.summary.setText(f"Loaded {self.trace_name}: {len(loaded):,} requests.")
        except Exception as exc:
            QMessageBox.critical(self, "Trace import failed", str(exc))

    def _parse_fractions(self) -> list[float]:
        try:
            values = [float(x.strip()) / 100.0 for x in self.fractions_edit.text().split(",") if x.strip()]
        except ValueError:
            raise ValueError("Cache fractions must be numbers separated by commas.")
        if not values:
            raise ValueError("Enter at least one cache fraction.")
        if any(not (0 < x <= 100) for x in [v * 100 for v in values]):
            raise ValueError("Each cache fraction must be greater than 0 and at most 100.")
        if len(set(values)) != len(values):
            raise ValueError("Cache fractions must not contain duplicates.")
        return sorted(values)

    def _run_experiment(self):
        if self.thread is not None and self.thread.isRunning():
            return
        try:
            fractions = self._parse_fractions()
            if self.use_loaded.isChecked():
                if not self.trace:
                    raise ValueError("Import a trace first, or uncheck the imported-trace option.")
                requests = list(self.trace)
                source = self.trace_name
            else:
                requests = generate_trace(
                    self.workload.currentText(),
                    self.request_count.value(),
                    self.block_count.value(),
                    self.seed.value()
                )
                source = self.workload.currentText()
            if not requests:
                raise ValueError("The request trace is empty.")
            self.current_requests = requests
        except Exception as exc:
            QMessageBox.warning(self, "Cannot run experiment", str(exc))
            return

        self.run_button.setEnabled(False)
        self.load_button.setEnabled(False)
        self.progress.setVisible(True)
        self.summary.setText(f"Running FIFO and LRU against {source}...")
        self.thread = QThread()
        self.worker = SimulationWorker(requests, fractions)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._show_results)
        self.worker.failed.connect(self._show_error)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.finished.connect(self._thread_finished)
        self.thread.start()

    @Slot(list, str)
    def _show_results(self, rows: list, unused: str):
        self.last_rows = rows
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            f = row["fifo_result"]
            l = row["lru_result"]
            values = [
                f"{row['fraction'] * 100:g}%",
                f"{row['capacity']:,}",
                f"{f.hit_rate:.2%}",
                f"{l.hit_rate:.2%}",
                f"{(l.hit_rate - f.hit_rate) * 100:+.2f} pp",
                f"{f.misses:,}",
                f"{l.misses:,}",
                f"{f.elapsed_ms:.2f} ms",
                f"{l.elapsed_ms:.2f} ms",
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c == 4:
                    item.setForeground(QColor("#70d6c2" if l.hit_rate >= f.hit_rate else "#f0a35e"))
                self.table.setItem(r, c, item)

        self.chart.set_rows(rows)
        total = rows[0]["fifo_result"].total if rows else 0
        unique = len(set(self.current_requests))
        best_lru = max((r["lru"] for r in rows), default=0.0)
        largest_gap = max((r["lru"] - r["fifo"] for r in rows), default=0.0)
        self.metric_requests.set_value(f"{total:,}")
        self.metric_unique.set_value(f"{unique:,}")
        self.metric_best.set_value(f"{best_lru:.1%}")
        self.metric_gap.set_value(f"{largest_gap * 100:+.2f} pp")
        avg_gap = sum(r["lru"] - r["fifo"] for r in rows) / len(rows) if rows else 0
        if avg_gap > 0:
            verdict = "LRU had the higher average hit rate."
        elif avg_gap < 0:
            verdict = "FIFO had the higher average hit rate."
        else:
            verdict = "The average hit rates were equal."
        self.summary.setText(f"Completed {len(rows)} cache-size tests. {verdict} Average difference: {avg_gap * 100:+.2f} percentage points.")
        self.export_button.setEnabled(bool(rows))

    @Slot(str)
    def _show_error(self, message: str):
        QMessageBox.critical(self, "Simulation failed", message)
        self.summary.setText(f"Simulation failed: {message}")

    @Slot()
    def _thread_finished(self):
        self.progress.setVisible(False)
        self.run_button.setEnabled(True)
        self.load_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
        if self.thread is not None:
            self.thread.deleteLater()
        self.worker = None
        self.thread = None

    def _export_csv(self):
        if not self.last_rows:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export experiment results", "cachelab_results.csv", "CSV files (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow([
                    "cache_fraction", "cache_capacity", "fifo_hits", "fifo_misses",
                    "fifo_hit_rate", "fifo_evictions", "fifo_time_ms",
                    "lru_hits", "lru_misses", "lru_hit_rate", "lru_evictions", "lru_time_ms",
                    "hit_rate_difference_percentage_points"
                ])
                for row in self.last_rows:
                    f, l = row["fifo_result"], row["lru_result"]
                    writer.writerow([
                        row["fraction"], row["capacity"], f.hits, f.misses,
                        f.hit_rate, f.evictions, f.elapsed_ms,
                        l.hits, l.misses, l.hit_rate, l.evictions, l.elapsed_ms,
                        (l.hit_rate - f.hit_rate) * 100
                    ])
            self.summary.setText(f"Results exported to {path}")
        except OSError as exc:
            QMessageBox.critical(self, "Export failed", str(exc))

    def closeEvent(self, event):
        if self.thread is not None and self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(3000)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
