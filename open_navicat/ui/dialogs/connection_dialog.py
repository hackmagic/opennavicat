"""Connection dialog — create and edit database connections."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from open_navicat.dal.connection_pool import connection_pool
from open_navicat.drivers.registry import DRIVER_REGISTRY, get_spec, is_file_engine
from open_navicat.errors import ERR_DRIVER_MISSING
from open_navicat.i18n import t
from open_navicat.models.connection import ConnectionInfo


class ConnectionDialog(QDialog):
    """Modal dialog for creating or editing a database connection."""

    def __init__(self, parent=None, info: ConnectionInfo | None = None) -> None:
        super().__init__(parent)
        self._info = info or ConnectionInfo()
        self._setup_ui()
        self._load_info()

    def _setup_ui(self) -> None:
        self.setWindowTitle(
            t("connection.new")
            if not self._info.name
            else f"{t('connection.edit')} {self._info.name}"
        )
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)

        # Tabs
        tabs = QTabWidget(self)

        # ---- General tab ----
        general = QWidget()
        general_layout = QFormLayout(general)

        self._edit_name = QLineEdit(self)
        self._edit_name.setPlaceholderText("My Database Server")
        general_layout.addRow(t("connection.name"), self._edit_name)

        self._combo_engine = QComboBox(self)
        # Populated from the driver registry so new engines appear without
        # touching this dialog.  i18n name when defined, spec label otherwise.
        for engine, spec in DRIVER_REGISTRY.items():
            label = t(f"connection.engine_{engine}")
            # t() echoes the key when untranslated; fall back to the spec label.
            self._combo_engine.addItem(
                label if label != f"connection.engine_{engine}" else spec.display_name, engine
            )
        self._combo_engine.currentIndexChanged.connect(self._on_engine_changed)
        general_layout.addRow(t("connection.engine"), self._combo_engine)

        self._edit_host = QLineEdit("127.0.0.1", self)
        general_layout.addRow(t("connection.host"), self._edit_host)

        self._spin_port = QSpinBox(self)
        self._spin_port.setRange(1, 65535)
        self._spin_port.setValue(3306)
        general_layout.addRow(t("connection.port"), self._spin_port)

        self._edit_user = QLineEdit("root", self)
        general_layout.addRow(t("connection.user"), self._edit_user)

        self._edit_password = QLineEdit(self)
        self._edit_password.setEchoMode(QLineEdit.EchoMode.Password)
        general_layout.addRow(t("connection.password"), self._edit_password)

        self._edit_database = QLineEdit(self)
        self._edit_database.setPlaceholderText("(leave empty to browse)")
        general_layout.addRow(t("connection.default_db"), self._edit_database)

        self._edit_charset = QLineEdit("utf8mb4", self)
        general_layout.addRow(t("connection.charset"), self._edit_charset)

        # Color picker
        self._combo_color = QComboBox(self)
        colors = [
            ("#4A90D9", t("connection.color_blue")),
            ("#4ec9b0", t("connection.color_green")),
            ("#dcdcaa", t("connection.color_yellow")),
            ("#f44747", t("connection.color_red")),
            ("#c586c0", t("connection.color_purple")),
            ("#ce9178", t("connection.color_orange")),
        ]
        for code, name in colors:
            self._combo_color.addItem(name, code)
        self._combo_color.setStyleSheet(
            "QComboBox { background: #1e1e1e; color: #ccc; border: 1px solid #3c3c3c; "
            "padding: 4px 8px; }"
        )
        general_layout.addRow(t("connection.color_label"), self._combo_color)

        tabs.addTab(general, t("settings.general"))

        # ---- SSH tab ----
        ssh_tab = QWidget()
        ssh_layout = QFormLayout(ssh_tab)

        self._chk_ssh = QCheckBox(t("connection.ssh"), self)
        self._chk_ssh.toggled.connect(self._toggle_ssh)
        ssh_layout.addRow(self._chk_ssh)

        self._edit_ssh_host = QLineEdit(self)
        self._edit_ssh_host.setEnabled(False)
        ssh_layout.addRow(t("connection.ssh.host"), self._edit_ssh_host)

        self._spin_ssh_port = QSpinBox(self)
        self._spin_ssh_port.setRange(1, 65535)
        self._spin_ssh_port.setValue(22)
        self._spin_ssh_port.setEnabled(False)
        ssh_layout.addRow(t("connection.ssh.port"), self._spin_ssh_port)

        self._edit_ssh_user = QLineEdit(self)
        self._edit_ssh_user.setEnabled(False)
        ssh_layout.addRow(t("connection.ssh.user"), self._edit_ssh_user)

        self._edit_ssh_pass = QLineEdit(self)
        self._edit_ssh_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_ssh_pass.setEnabled(False)
        ssh_layout.addRow(t("connection.ssh.password"), self._edit_ssh_pass)

        self._edit_ssh_key = QLineEdit(self)
        self._edit_ssh_key.setEnabled(False)
        self._edit_ssh_key.setPlaceholderText("Path to private key file")
        ssh_layout.addRow(t("connection.ssh.key_file"), self._edit_ssh_key)

        tabs.addTab(ssh_tab, t("connection.tab_ssh"))

        # ---- SSL tab ----
        ssl_tab = QWidget()
        ssl_layout = QFormLayout(ssl_tab)

        self._chk_ssl = QCheckBox(t("connection.ssl"), self)
        self._chk_ssl.toggled.connect(self._toggle_ssl)
        ssl_layout.addRow(self._chk_ssl)

        self._combo_ssl_mode = QComboBox(self)
        self._combo_ssl_mode.addItem(t("connection.ssl.mode_require"), "require")
        self._combo_ssl_mode.addItem(t("connection.ssl.mode_verify_ca"), "verify-ca")
        self._combo_ssl_mode.addItem(t("connection.ssl.mode_verify_full"), "verify-full")
        self._combo_ssl_mode.setEnabled(False)
        ssl_layout.addRow(t("connection.ssl.mode"), self._combo_ssl_mode)

        self._edit_ssl_ca = QLineEdit(self)
        self._edit_ssl_ca.setEnabled(False)
        ssl_layout.addRow(t("connection.ssl.ca"), self._edit_ssl_ca)

        self._edit_ssl_cert = QLineEdit(self)
        self._edit_ssl_cert.setEnabled(False)
        ssl_layout.addRow(t("connection.ssl.cert"), self._edit_ssl_cert)

        self._edit_ssl_key = QLineEdit(self)
        self._edit_ssl_key.setEnabled(False)
        ssl_layout.addRow(t("connection.ssl.key"), self._edit_ssl_key)

        tabs.addTab(ssl_tab, "SSL")

        layout.addWidget(tabs)

        # ---- Test, Copy URI & Save buttons ----
        btn_layout = QHBoxLayout()
        self._btn_test = QPushButton(t("connection.test"), self)
        self._btn_test.clicked.connect(self._test_connection)
        btn_layout.addWidget(self._btn_test)

        self._btn_copy_uri = QPushButton(t("connection.copy_uri"), self)
        self._btn_copy_uri.clicked.connect(self._copy_uri)
        btn_layout.addWidget(self._btn_copy_uri)

        btn_layout.addStretch()

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        button_box.button(QDialogButtonBox.StandardButton.Ok).setText(t("common.ok"))
        button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(t("common.cancel"))
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        btn_layout.addWidget(button_box)

        layout.addLayout(btn_layout)

    def _load_info(self) -> None:
        self._edit_name.setText(self._info.name)
        idx = self._combo_engine.findData(self._info.engine)
        if idx >= 0:
            self._combo_engine.setCurrentIndex(idx)
        self._edit_host.setText(self._info.host)
        self._spin_port.setValue(self._info.port)
        self._edit_user.setText(self._info.user)
        self._edit_password.setText(self._info.password)
        self._edit_database.setText(self._info.database)
        self._edit_charset.setText(self._info.charset)

        # Color
        for i in range(self._combo_color.count()):
            if self._combo_color.itemData(i) == self._info.color:
                self._combo_color.setCurrentIndex(i)
                break

        if self._info.use_ssh:
            self._chk_ssh.setChecked(True)
            self._edit_ssh_host.setText(self._info.ssh_host)
            self._spin_ssh_port.setValue(self._info.ssh_port)
            self._edit_ssh_user.setText(self._info.ssh_user)
            self._edit_ssh_pass.setText(self._info.ssh_password)
            self._edit_ssh_key.setText(self._info.ssh_key_file)

        if self._info.use_ssl:
            self._chk_ssl.setChecked(True)
            mode_idx = self._combo_ssl_mode.findData(self._info.effective_ssl_mode())
            if mode_idx >= 0:
                self._combo_ssl_mode.setCurrentIndex(mode_idx)
            self._edit_ssl_ca.setText(self._info.ssl_ca)
            self._edit_ssl_cert.setText(self._info.ssl_cert)
            self._edit_ssl_key.setText(self._info.ssl_key)

    # ---- public API ----

    def connection_info(self) -> ConnectionInfo:
        """Return the ConnectionInfo populated from the dialog fields."""
        return ConnectionInfo(
            id=self._info.id,
            name=self._edit_name.text().strip(),
            engine=self._combo_engine.currentData(),
            host=self._edit_host.text().strip(),
            port=self._spin_port.value(),
            user=self._edit_user.text().strip(),
            password=self._edit_password.text(),
            database=self._edit_database.text().strip(),
            charset=self._edit_charset.text().strip(),
            use_ssh=self._chk_ssh.isChecked(),
            ssh_host=self._edit_ssh_host.text().strip(),
            ssh_port=self._spin_ssh_port.value(),
            ssh_user=self._edit_ssh_user.text().strip(),
            ssh_password=self._edit_ssh_pass.text(),
            ssh_key_file=self._edit_ssh_key.text().strip(),
            use_ssl=self._chk_ssl.isChecked(),
            ssl_mode=(
                str(self._combo_ssl_mode.currentData() or "")
                if self._chk_ssl.isChecked()
                else ""
            ),
            ssl_ca=self._edit_ssl_ca.text().strip(),
            ssl_cert=self._edit_ssl_cert.text().strip(),
            ssl_key=self._edit_ssl_key.text().strip(),
            color=self._combo_color.currentData(),
        )

    # ---- slots ----

    @Slot(bool)
    def _toggle_ssh(self, enabled: bool) -> None:
        for widget in (
            self._edit_ssh_host,
            self._spin_ssh_port,
            self._edit_ssh_user,
            self._edit_ssh_pass,
            self._edit_ssh_key,
        ):
            widget.setEnabled(enabled)

    @Slot(bool)
    def _toggle_ssl(self, enabled: bool) -> None:
        for widget in (
            self._combo_ssl_mode,
            self._edit_ssl_ca,
            self._edit_ssl_cert,
            self._edit_ssl_key,
        ):
            widget.setEnabled(enabled)

    @Slot(int)
    def _on_engine_changed(self, _index: int) -> None:
        engine = self._combo_engine.currentData()
        spec = get_spec(engine)
        is_file = is_file_engine(engine)
        # Legacy layout: SQLite keeps the file path in `host`; newer file
        # engines (duckdb) use the database field instead.
        is_legacy_file = engine == "sqlite"
        is_nosql = engine in ("mongodb", "redis")

        if is_legacy_file:
            self._edit_host.setPlaceholderText("Path to .db file")
        elif is_file:
            self._edit_host.setPlaceholderText("")
            self._edit_database.setPlaceholderText("Path to database file, or :memory:")
        else:
            self._edit_host.setPlaceholderText("")
            self._edit_database.setPlaceholderText("(leave empty to browse)")

        self._edit_host.setEnabled(not is_legacy_file)
        self._spin_port.setEnabled(not is_file)
        self._edit_user.setEnabled(not is_file)
        self._edit_password.setEnabled(not is_file)
        # Database carries the file path for file engines.
        self._edit_database.setEnabled(True)
        self._edit_charset.setEnabled(not is_file and not is_nosql)

        if not is_file and spec.default_port:
            self._spin_port.setValue(spec.default_port)

    @Slot()
    def _test_connection(self) -> None:
        info = self.connection_info()
        self._btn_test.setEnabled(False)
        self._btn_test.setText(t("connection.testing"))
        self._btn_test.repaint()

        success = connection_pool.open(info)
        if success:
            connection_pool.close(info.id)
            QMessageBox.information(self, "Success", t("connection.success"))
        else:
            # The pool records a structured NavicatError (code + redacted detail).
            err = connection_pool.last_error
            msg = err.render() if err is not None else t("connection.failed")
            if err is not None and err.code == ERR_DRIVER_MISSING:
                # "Could not connect to the server." is actively misleading when
                # the real problem is that this build shipped without the driver.
                spec = get_spec(info.engine)
                hint = spec.install_hint or t("connection.driver_missing_hint")
                msg = f"{err.render()}\n\n{hint}"
            QMessageBox.warning(self, "Failed", msg)

        self._btn_test.setText(t("connection.test"))
        self._btn_test.setEnabled(True)

    @Slot()
    def _copy_uri(self) -> None:
        info = self.connection_info()
        # Render through the DSN module so file engines and credential
        # encoding behave like `conn test <dsn>`.
        from open_navicat.drivers.dsn import info_to_dsn

        uri = info_to_dsn(info, include_password=True)
        QGuiApplication.clipboard().setText(uri)
