"""Program update dialog and startup check."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from open_navicat import __version__
from open_navicat.config import config
from open_navicat.i18n import t
from open_navicat.services.update_service import (
    InstallResult,
    UpdateCheck,
    UpdateInfo,
    UpdateService,
    detect_flavor,
    is_frozen,
    is_prerelease,
    update_interval_elapsed,
)
from open_navicat.ui.async_runner import AsyncCall

logger = logging.getLogger("opennavicat.update_dialog")

#: Background startup checks run at most once per interval.  The timestamp is
#: recorded by ``UpdateService.check`` so manual checks also count.
STARTUP_CHECK_INTERVAL_HOURS = 24.0


class UpdateDialog(QDialog):
    """Check for a new release, download it and install it.

    Network work runs through :class:`AsyncCall`; every slot that touches
    widgets is therefore on the GUI thread.  A user who closes the dialog mid
    download abandons the transfer at the next chunk boundary.
    """

    progress_changed = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        service: UpdateService | None = None,
        check_result: UpdateCheck | None = None,
        auto_download: bool = False,
    ) -> None:
        super().__init__(parent)
        self._service = service or UpdateService(flavor=detect_flavor())
        self._check_result = check_result
        self._auto_download = auto_download
        self._info: UpdateInfo | None = check_result.info if check_result else None
        self._downloaded_path: Path | None = None
        self._check_call: AsyncCall | None = None
        self._download_call: AsyncCall | None = None
        self._install_call: AsyncCall | None = None
        self._aborted = False
        self._last_percent = -1

        self.setWindowTitle(t("update.title"))
        self.setMinimumWidth(560)
        self._build_ui()
        self.progress_changed.connect(self._set_progress)
        QTimer.singleShot(0, self._begin)

    # ---- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        self._header = QLabel(
            t("update.current", version=__version__)
            + "\n"
            + t("update.target", target=self._service.target),
            self,
        )
        self._header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._header)

        self._status = QLabel("", self)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._progress = QProgressBar(self)
        self._progress.setRange(0, 100)
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        self._notes = QTextBrowser(self)
        self._notes.setOpenExternalLinks(False)
        self._notes.setVisible(False)
        self._notes.setMinimumHeight(140)
        layout.addWidget(self._notes, 1)

        buttons = QHBoxLayout()
        self._btn_ignore = QPushButton(t("update.btn_ignore"), self)
        self._btn_ignore.clicked.connect(self._ignore_version)
        buttons.addWidget(self._btn_ignore)
        buttons.addStretch(1)
        self._btn_check = QPushButton(t("update.btn_check"), self)
        self._btn_check.clicked.connect(self.start_check)
        buttons.addWidget(self._btn_check)
        self._btn_install = QPushButton(t("update.btn_update"), self)
        self._btn_install.setDefault(True)
        self._btn_install.clicked.connect(self._on_primary)
        buttons.addWidget(self._btn_install)
        self._btn_close = QPushButton(t("update.btn_close"), self)
        self._btn_close.clicked.connect(self.reject)
        buttons.addWidget(self._btn_close)
        layout.addLayout(buttons)

        self._btn_ignore.setVisible(False)
        self._btn_install.setEnabled(False)

    # ---- check -------------------------------------------------------------

    @Slot()
    def _begin(self) -> None:
        if self._check_result is not None:
            self._apply_result(self._check_result)
        else:
            self.start_check()

    @Slot()
    def start_check(self) -> None:
        if self._check_call is not None and self._check_call.running:
            return
        self._set_busy(True)
        self._status.setText(t("update.checking"))
        self._progress.setVisible(False)
        self._notes.setVisible(False)
        self._btn_install.setEnabled(False)
        call = AsyncCall(self)
        call.succeeded.connect(self._on_checked)
        call.failed.connect(self._on_check_failed)
        self._check_call = call
        call.start(
            lambda: self._service.check(allow_prerelease=is_prerelease(__version__))
        )

    @Slot(object)
    def _on_checked(self, result: UpdateCheck) -> None:
        self._check_result = result
        self._apply_result(result)

    @Slot(str)
    def _on_check_failed(self, message: str) -> None:
        if message == "cancelled":
            return
        self._set_busy(False)
        self._status.setText(t("update.check_failed", error=message))
        self._btn_install.setEnabled(False)

    def _apply_result(self, result: UpdateCheck) -> None:
        self._set_busy(False)
        self._info = result.info
        self._downloaded_path = None
        if result.reason == "available" and result.info is not None:
            self._status.setText(t("update.available", version=result.latest_version))
            self._show_notes(result.info.notes)
            self._btn_ignore.setVisible(True)
            self._btn_install.setText(t("update.btn_update"))
            self._btn_install.setEnabled(True)
            if self._auto_download:
                QTimer.singleShot(0, self._start_download)
        elif result.reason == "ignored" and result.info is not None:
            self._status.setText(t("update.ignored_version", version=result.latest_version))
            self._show_notes(result.info.notes)
            self._btn_ignore.setVisible(False)
            self._btn_install.setText(t("update.btn_update"))
            self._btn_install.setEnabled(True)
        elif result.reason == "prerelease":
            self._status.setText(t("update.prerelease", version=result.latest_version))
            self._btn_ignore.setVisible(False)
            self._btn_install.setEnabled(False)
        elif result.reason == "unsupported":
            self._status.setText(result.error or t("update.unsupported"))
            self._btn_ignore.setVisible(False)
            self._btn_install.setEnabled(False)
        elif result.reason == "error":
            self._status.setText(t("update.check_failed", error=result.error or ""))
            self._btn_ignore.setVisible(False)
            self._btn_install.setEnabled(False)
        else:
            self._status.setText(t("update.up_to_date", version=result.current_version))
            self._btn_ignore.setVisible(False)
            self._btn_install.setEnabled(False)

    def _show_notes(self, notes: str) -> None:
        text = (notes or "").strip()
        if not text:
            self._notes.setVisible(False)
            return
        if hasattr(self._notes, "setMarkdown"):
            self._notes.setMarkdown(text)
        else:  # pragma: no cover - older Qt
            self._notes.setPlainText(text)
        self._notes.setVisible(True)

    # ---- download / install ------------------------------------------------

    @Slot()
    def _on_primary(self) -> None:
        if self._downloaded_path is not None:
            self._install()
        else:
            self._start_download()

    def _start_download(self) -> None:
        if self._info is None or self._downloaded_path is not None:
            return
        if self._download_call is not None and self._download_call.running:
            return
        info = self._info
        self._aborted = False
        self._last_percent = -1
        self._btn_install.setEnabled(False)
        self._btn_check.setEnabled(False)
        self._btn_ignore.setEnabled(False)
        self._status.setText(t("update.downloading", version=info.version))
        self._progress.setValue(0)
        self._progress.setVisible(True)
        call = AsyncCall(self)
        call.succeeded.connect(self._on_downloaded)
        call.failed.connect(self._on_download_failed)
        self._download_call = call

        def report(done: int, total: int) -> None:
            if self._aborted:
                return
            percent = int(done * 100 / total) if total > 0 else -1
            if percent != self._last_percent:
                self._last_percent = percent
                self.progress_changed.emit(percent)

        call.start(
            lambda: self._service.download(
                info,
                progress=report,
                cancel=lambda: self._aborted,
            )
        )

    @Slot(int)
    def _set_progress(self, percent: int) -> None:
        if percent < 0:
            self._progress.setRange(0, 0)
        else:
            self._progress.setRange(0, 100)
            self._progress.setValue(max(0, min(100, percent)))

    @Slot(object)
    def _on_downloaded(self, path_obj: object) -> None:
        self._downloaded_path = Path(str(path_obj))
        self._btn_check.setEnabled(True)
        self._btn_ignore.setEnabled(True)
        self._btn_install.setEnabled(True)
        self._btn_install.setText(t("update.btn_install"))
        self._progress.setRange(0, 100)
        self._progress.setValue(100)
        self._status.setText(t("update.download_done"))

    @Slot(str)
    def _on_download_failed(self, message: str) -> None:
        if message == "cancelled":
            return
        self._btn_check.setEnabled(True)
        self._btn_ignore.setEnabled(True)
        self._btn_install.setEnabled(self._info is not None)
        self._progress.setVisible(False)
        self._status.setText(t("update.download_failed", error=message))

    def _install(self) -> None:
        if self._info is None or self._downloaded_path is None:
            return
        if self._install_call is not None and self._install_call.running:
            return
        answer = QMessageBox.question(
            self,
            t("update.title"),
            t("update.confirm_install", version=self._info.version),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        info = self._info
        path = self._downloaded_path
        self._set_busy(True)
        self._status.setText(t("update.installing", version=info.version))
        call = AsyncCall(self)
        call.succeeded.connect(self._on_installed)
        call.failed.connect(self._on_install_failed)
        self._install_call = call
        call.start(
            lambda: self._service.install_downloaded(info, path, restart=True)
        )

    @Slot(object)
    def _on_installed(self, result: InstallResult) -> None:
        self._set_busy(False)
        if not result.applied:
            # Source checkout / pip install: show the command instead of
            # pretending the running interpreter was replaced.
            QMessageBox.information(
                self,
                t("update.title"),
                t(
                    "update.source_instructions",
                    version=self._info.version if self._info else "",
                ),
            )
            self._btn_install.setEnabled(False)
            self._status.setText(t("update.source_install_hint"))
            return
        QMessageBox.information(self, t("update.title"), t("update.install_done"))
        self.accept()
        qt_app = QApplication.instance()
        if qt_app is not None and is_frozen():
            # On Windows the helper waits for this PID to exit; on POSIX the
            # replacement already started and this old process just leaves.
            qt_app.quit()

    @Slot(str)
    def _on_install_failed(self, message: str) -> None:
        if message == "cancelled":
            return
        self._set_busy(False)
        self._btn_install.setEnabled(True)
        self._status.setText(t("update.install_failed", error=message))

    # ---- misc --------------------------------------------------------------

    @Slot()
    def _ignore_version(self) -> None:
        if self._info is None:
            return
        try:
            config.set("update.ignored_version", self._info.version)
        except Exception as exc:  # noqa: BLE001 - settings failure is not fatal
            logger.warning("could not persist ignored update version: %s", exc)
            return
        self._btn_ignore.setEnabled(False)
        self._btn_ignore.setText(t("update.ignored"))
        self._status.setText(t("update.ignored_done", version=self._info.version))

    def _set_busy(self, busy: bool) -> None:
        self._btn_check.setEnabled(not busy)
        if busy:
            self._btn_install.setEnabled(False)
            self._btn_ignore.setEnabled(False)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._aborted = True
        for call in (self._check_call, self._download_call, self._install_call):
            if call is not None and call.running:
                call.cancel()
        super().closeEvent(event)


def check_for_updates_on_startup(window: QWidget) -> None:
    """Run a silent check after startup and open the dialog only if a newer
    release exists.  Respects ``general.auto_update`` and the check interval.
    """

    if not bool(config.get("general.auto_update", True)):
        return
    service = UpdateService(flavor=detect_flavor())
    state = service.state()
    if not update_interval_elapsed(state.get("last_check") or "", STARTUP_CHECK_INTERVAL_HOURS):
        return
    call = AsyncCall(window)
    window._startup_update_call = call  # type: ignore[attr-defined]

    def on_result(result: UpdateCheck) -> None:
        if result.reason == "available" and result.info is not None:
            dialog = UpdateDialog(
                window,
                service=service,
                check_result=result,
                auto_download=bool(config.get("general.auto_download", False)),
            )
            window._startup_update_dialog = dialog  # type: ignore[attr-defined]
            dialog.exec()

    def on_failed(message: str) -> None:
        if message != "cancelled":
            logger.info("startup update check failed: %s", message)

    call.succeeded.connect(on_result)
    call.failed.connect(on_failed)
    call.start(lambda: service.check(allow_prerelease=is_prerelease(__version__)))
