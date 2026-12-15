"""Object Browser — tree view of connections, databases, and database objects."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from open_navicat.dal.connection_pool import connection_pool
from open_navicat.dal.local_config import local_db
from open_navicat.i18n import t
from open_navicat.models.connection import ConnectionInfo
from open_navicat.services.connection_import import IMPORT_FORMATS
from open_navicat.services.object_catalog import (
    Catalog,
    ObjectKind,
    objects_from_names,
    objects_from_routines,
    objects_from_table_info,
    objects_from_triggers,
    search_across,
)
from open_navicat.sql.quoting import quote_identifier, quote_literal, quote_qualified
from open_navicat.ui.dialogs.connection_dialog import ConnectionDialog

logger = logging.getLogger("opennavicat.browser")


def _fmt_bytes(n: int | float) -> str:
    """Format byte count to human-readable string."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _maintenance_sql(engine: str, operation: str, database: str, table: str) -> str | None:
    """Build the maintenance statement one engine accepts, or ``None``.

    MySQL's CHECK/OPTIMIZE/REPAIR/ANALYZE have no universal equivalents, so each
    engine gets the statements it actually supports instead of MySQL syntax
    everywhere (a syntax error on every other engine).
    """
    ref = quote_qualified(table, engine, database)
    if engine in ("mysql", "mariadb"):
        verb = {
            "check": "CHECK TABLE",
            "optimize": "OPTIMIZE TABLE",
            "repair": "REPAIR TABLE",
            "analyze": "ANALYZE TABLE",
        }.get(operation)
        return f"{verb} {ref}" if verb else None
    if engine == "postgresql":
        if operation == "analyze":
            return f"ANALYZE {ref}"
        if operation == "vacuum":
            return f"VACUUM (ANALYZE) {ref}"
        return None
    if engine == "sqlite":
        # ANALYZE/REINDEX take a bare (attached-)schema object name.
        if operation == "analyze":
            return f"ANALYZE {quote_identifier(table, engine)}"
        if operation == "reindex":
            return f"REINDEX {quote_identifier(table, engine)}"
        return None
    if engine == "sqlserver":
        if operation == "check":
            # DBCC takes a quoted string, best-effort two-part reference.
            return f"DBCC CHECKTABLE ('{database}.{table}')"
        if operation == "analyze":
            return f"UPDATE STATISTICS {ref}"
        return None
    if engine == "clickhouse" and operation == "optimize":
        return f"OPTIMIZE TABLE {ref}"
    if engine == "oracle" and operation == "analyze":
        return f"ANALYZE TABLE {ref} COMPUTE STATISTICS"
    return None


def _rename_table_sql(
    engine: str, old_ref: str, old_name: str, new_name: str, database: str
) -> str:
    """Rename statement the engine actually accepts.

    ``RENAME TABLE a TO b`` is MySQL's multi-table form; PostgreSQL, SQL Server
    and SQLite have no such statement, so renaming used to fail on every engine
    but MySQL.  Oracle uses the same ``ALTER TABLE ... RENAME TO`` shape as
    PostgreSQL.
    """
    if engine in ("mysql", "mariadb"):
        return f"RENAME TABLE {old_ref} TO {quote_qualified(new_name, engine, database)}"
    if engine in ("postgresql", "oracle", "sqlite", "clickhouse"):
        return f"ALTER TABLE {old_ref} RENAME TO {quote_identifier(new_name, engine)}"
    if engine == "sqlserver":
        # sp_rename takes strings, not identifiers; the schema stays the same.
        return (
            f"EXEC sp_rename '{database}.{old_name}', '{new_name}'"
            if database
            else f"EXEC sp_rename '{old_name}', '{new_name}'"
        )
    return f"ALTER TABLE {old_ref} RENAME TO {quote_identifier(new_name, engine)}"


def _maintenance_actions(engine: str) -> list[tuple[str, str]]:
    """(operation key, i18n label key) pairs this engine actually supports."""
    if engine in ("mysql", "mariadb"):
        return [
            ("check", "browser.check_table"),
            ("optimize", "browser.optimize_table"),
            ("repair", "browser.repair_table"),
            ("analyze", "browser.analyze_table"),
        ]
    if engine == "postgresql":
        return [("analyze", "browser.analyze_table"), ("vacuum", "browser.vacuum_table")]
    if engine == "sqlite":
        return [("analyze", "browser.analyze_table"), ("reindex", "browser.reindex_table")]
    if engine == "sqlserver":
        return [("check", "browser.check_table"), ("analyze", "browser.analyze_table")]
    if engine == "clickhouse":
        return [("optimize", "browser.optimize_table")]
    if engine == "oracle":
        return [("analyze", "browser.analyze_table")]
    return []


class ObjectBrowser(QTreeWidget):
    """Tree navigation pane showing all connections and their database objects."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._search_bar = QLineEdit(self)
        # Object index per (connection, database), filled as databases are
        # expanded.  The search box reads from it, so a search can reach objects
        # the user never opened by hand.
        self._catalogs: dict[tuple[str, str], Catalog] = {}
        # Results of the last cross-database search, shown as a flat list.
        self._search_results_item: QTreeWidgetItem | None = None
        # The "导入/导出" dropdown that floats above the tree's top margin.
        self._io_button: QPushButton | QToolButton | None = None
        self._setup_ui()
        self._setup_io_menu()
        self._load_saved_connections()

    def _setup_ui(self) -> None:
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setAnimated(True)
        self.setIndentation(16)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.itemDoubleClicked.connect(self._on_item_double_click)

        self._search_bar.setPlaceholderText(t("browser.search_connections"))
        self._search_bar.textChanged.connect(self._filter_connections)
        # Reserve space at top for the search bar and the export menu button.
        self.setContentsMargins(0, 26, 0, 0)
        self._search_bar.setGeometry(2, 2, self.width() - 4, 22)

    def _setup_io_menu(self) -> None:
        """Build the "导入/导出" dropdown pinned to the tree's top-right corner.

        This is the sidebar-header menu the reference Navicat screenshot shows:
        one dropdown holding an entry per importable tool plus the export
        action, so migration never depends on knowing which file to pick from a
        generic dialog first.
        """
        button = QToolButton(self)
        button.setObjectName("ioMenuButton")
        button.setText(t("browser.io_menu"))
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setAutoRaise(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)

        menu = QMenu(button)
        for fmt in IMPORT_FORMATS:
            action = menu.addAction(t(f"browser.import_format.{fmt.key}"))
            # Bind fmt per-iteration; a bare closure would import the last one.
            action.triggered.connect(lambda _checked=False, key=fmt.key: self._import_as(key))
        menu.addSeparator()
        export_action = menu.addAction(t("browser.export_connections_menu"))
        export_action.triggered.connect(lambda: self.export_connections_file())
        button.setMenu(menu)

        self._io_button = button
        self._position_io_menu()

    def _position_io_menu(self) -> None:
        """Keep the menu button in the strip reserved above the tree.

        Positions are recomputed from the current width rather than cached, so
        a sidebar resize or a late geometry change cannot strand the button
        outside the widget.
        """
        if self._io_button is None:
            return
        self._io_button.adjustSize()
        width = min(self._io_button.sizeHint().width(), max(40, self.width() - 4))
        self._io_button.setGeometry(max(2, self.width() - width - 2), 1, width, 24)
        self._io_button.raise_()

    def _import_as(self, fmt: str) -> int:
        """Import using an explicitly chosen source format."""
        return self.import_connections(fmt=fmt)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_header_widgets()

    def _layout_header_widgets(self) -> None:
        """Share the reserved top strip between the search box and the menu button."""
        button_width = 0
        if self._io_button is not None:
            button_width = min(self._io_button.sizeHint().width(), max(40, self.width() - 44)) + 4
        self._search_bar.setGeometry(2, 2, max(40, self.width() - button_width - 4), 22)
        self._position_io_menu()

    # ---- public API ----

    def add_connection(self, info: ConnectionInfo) -> None:
        """Add a connected server to the tree and expand."""
        logger.info("ObjectBrowser.add_connection: name=%s id=%s", info.name, info.id)

        # Find or create group parent
        parent: QTreeWidget | QTreeWidgetItem = self
        if info.group:
            parent = self._find_or_create_group(info.group)

        item = QTreeWidgetItem(parent)
        item.setText(0, info.display_name)
        item.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {
                "type": "connection",
                "id": info.id,
                "info": info,
            },
        )
        item.setToolTip(0, info.dsn)
        item.setExpanded(True)
        if info.color:
            item.setForeground(0, QBrush(QColor(info.color)))

        # Add loading placeholder
        loading = QTreeWidgetItem(item)
        loading.setText(0, t("browser.loading"))

        # Persist
        local_db.save_connection(info)
        logger.info(
            "ObjectBrowser.add_connection: tree item added, childCount=%d", item.childCount()
        )

        # Auto-expand to load databases
        self._expand_connection(item)

    def _find_or_create_group(self, group_name: str) -> QTreeWidgetItem:
        """Find existing group item or create one."""
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            if item is None:
                continue
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data.get("type") == "group" and data.get("name") == group_name:
                return item
        # Create new group item
        group_item = QTreeWidgetItem(self)
        group_item.setText(0, f"📁 {group_name}")
        group_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "group", "name": group_name})
        group_item.setFlags(group_item.flags() | Qt.ItemFlag.ItemIsDropEnabled)
        group_item.setExpanded(True)
        return group_item

    # ---- internal ----

    def _load_saved_connections(self) -> None:
        connections = local_db.list_connections()
        # Group connections by group field, preserve order within groups
        groups: dict[str, list[ConnectionInfo]] = {}
        ungrouped: list[ConnectionInfo] = []
        for conn in connections:
            if conn.group:
                groups.setdefault(conn.group, []).append(conn)
            else:
                ungrouped.append(conn)

        # Add favorites section
        favorites = local_db.list_favorites()
        if favorites:
            fav_item = QTreeWidgetItem(self)
            fav_item.setText(0, "⭐ Favorites")
            fav_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "favorites"})
            fav_item.setExpanded(True)
            for fav in favorites:
                fav_child = QTreeWidgetItem(fav_item)
                fav_child.setText(0, f"{fav['type']}: {fav['name']}")
                fav_child.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "type": fav["type"],
                        "id": fav.get("connection_id", ""),
                        "name": fav["name"],
                        "database": fav.get("database", ""),
                    },
                )

        # Add group folder items
        for group_name in sorted(groups):
            group_item = QTreeWidgetItem(self)
            group_item.setText(0, f"📁 {group_name}")
            group_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "group", "name": group_name})
            group_item.setFlags(group_item.flags() | Qt.ItemFlag.ItemIsDropEnabled)
            group_item.setExpanded(True)
            for conn in groups[group_name]:
                self._create_connection_item(conn, group_item)

        # Ungrouped connections at root
        for conn in ungrouped:
            self._create_connection_item(conn, self)

    def _create_connection_item(
        self, conn: ConnectionInfo, parent: QTreeWidget | QTreeWidgetItem
    ) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent)
        item.setText(0, conn.display_name)
        item.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {
                "type": "connection",
                "id": conn.id,
                "info": conn,
            },
        )
        item.setToolTip(0, conn.dsn)
        # Apply connection color
        if conn.color:
            item.setForeground(0, QBrush(QColor(conn.color)))
        return item

    # ---- search / filter ----

    def _filter_connections(self, text: str) -> None:
        """Search objects, falling back to filtering the tree.

        Typing two or more characters searches the object index across every
        database that has been expanded; anything shorter just filters the tree
        by name, which is what a single letter is usually for.
        """
        query = text.strip()
        if len(query) >= 2 and self._catalogs:
            self._show_search_results(query)
            return
        self._clear_search_results()
        lowered = query.lower()
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            if item is None:
                continue
            self._apply_filter(item, lowered)

    def _clear_search_results(self) -> None:
        """Remove the flat results tree, if one is showing."""
        if self._search_results_item is None:
            return
        index = self.indexOfTopLevelItem(self._search_results_item)
        if index >= 0:
            self.takeTopLevelItem(index)
        self._search_results_item = None
        for i in range(self.topLevelItemCount()):
            self.topLevelItem(i).setHidden(False)

    def _show_search_results(self, query: str) -> None:
        """Render matches as a flat list so they are visible without expanding."""
        found = self.search_objects(query)
        self._clear_search_results()

        if not found:
            # Show the miss explicitly: leaving the previous tree up would look
            # like the search had silently done nothing.
            root = QTreeWidgetItem(self)
            root.setText(0, t("browser.search_none", query=query))
            root.setData(0, Qt.ItemDataRole.UserRole, {"type": "search_root"})
            self._search_results_item = root
            for i in range(self.topLevelItemCount()):
                item = self.topLevelItem(i)
                if item is not root:
                    item.setHidden(True)
            return

        root = QTreeWidgetItem(self)
        total = sum(len(v) for v in found.values())
        root.setText(0, t("browser.search_results") + f"  ({total})")
        root.setData(0, Qt.ItemDataRole.UserRole, {"type": "search_root"})
        root.setExpanded(True)

        for conn_name, refs in found.items():
            node = QTreeWidgetItem(root)
            node.setText(0, conn_name)
            node.setData(0, Qt.ItemDataRole.UserRole, {"type": "search_group"})
            for ref in refs:
                child = QTreeWidgetItem(node)
                label = ref.qualified_name if ref.database else ref.name
                if ref.parent:
                    label += f"  ({ref.parent})"
                child.setText(0, f"{label}  -  {ref.kind.value}")
                child.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "type": ref.kind.value,
                        "name": ref.name,
                        "parent": ref.parent,
                        "database": ref.database,
                        "connection_id": ref.connection_id,
                    },
                )
        self._search_results_item = root

        # Hide the normal tree while a result list is showing, so the two do not
        # interleave into something unreadable.
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            if item is not root:
                item.setHidden(True)

    def _apply_filter(self, item: QTreeWidgetItem, text: str) -> bool:
        """Recursively apply filter, return True if item or any child matches."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        item_type = data.get("type") if data else ""

        if item_type == "group":
            any_child_visible = False
            for j in range(item.childCount()):
                if self._apply_filter(item.child(j), text):
                    any_child_visible = True
            item.setHidden(not any_child_visible)
            return any_child_visible

        if item_type == "connection":
            name = item.text(0).lower()
            matches = not text or text in name
            item.setHidden(not matches)
            return matches

        return True

    @Slot(object)
    def _show_context_menu(self, pos) -> None:
        item = self.itemAt(pos)
        if not item:
            return

        menu = QMenu(self)
        data = item.data(0, Qt.ItemDataRole.UserRole)
        obj_type = data.get("type") if data else None

        if obj_type == "connection":
            act_close = menu.addAction(t("browser.close_connection"))
            act_close.triggered.connect(lambda: self._disconnect_connection(item))
            act_new_conn = menu.addAction(t("browser.new_connection"))
            act_new_conn.triggered.connect(lambda: self._new_connection(item))
            act_copy_conn = menu.addAction(t("browser.copy_connection"))
            act_copy_conn.triggered.connect(lambda: self._copy_connection(item))
            menu.addSeparator()
            act_edit = menu.addAction(t("browser.edit_connection"))
            act_edit.triggered.connect(lambda: self._edit_connection(item))
            act_delete = menu.addAction(t("browser.delete_connection"))
            act_delete.triggered.connect(lambda: self._remove_connection(item))
            menu.addSeparator()
            act_new_db = menu.addAction(t("browser.new_database"))
            act_new_db.triggered.connect(lambda: self._new_database(item))
            act_query = menu.addAction(t("browser.new_query"))
            act_query.triggered.connect(lambda: self._open_query_tab(item))
            act_sql_file = menu.addAction(t("browser.run_sql_file"))
            act_sql_file.triggered.connect(lambda: self._run_sql_file(item))
            menu.addSeparator()
            act_import = menu.addAction(t("browser.import_connection"))
            act_import.triggered.connect(lambda: self._wizard_import(item))
            act_export = menu.addAction(t("browser.export_connection"))
            act_export.triggered.connect(lambda: self._wizard_export(item))
            menu.addSeparator()
            act_reload = menu.addAction(t("browser.reload"))
            act_reload.triggered.connect(lambda: self._refresh_connection(item))
            act_star = menu.addAction(t("browser.add_favorite"))
            act_star.triggered.connect(lambda: self._toggle_favorite(item))
            menu.addSeparator()
            act_refresh = menu.addAction(t("browser.refresh"))
            act_refresh.triggered.connect(lambda: self._refresh_connection(item))
            act_disconnect = menu.addAction(t("browser.disconnect"))
            act_disconnect.triggered.connect(lambda: self._disconnect_connection(item))
            menu.addSeparator()
            # Group assignment
            act_group = menu.addMenu(t("browser.assign_to_group"))
            no_group = act_group.addAction(t("browser.no_group"))
            no_group.triggered.connect(lambda: self._set_connection_group(item, ""))
            act_group.addSeparator()
            for g in local_db.list_groups():
                ga = act_group.addAction(g)
                ga.triggered.connect(lambda checked, gn=g: self._set_connection_group(item, gn))

        elif obj_type == "group":
            act_new_conn = menu.addAction(t("browser.new_connection_in_group"))
            act_new_conn.triggered.connect(lambda: self._new_connection_in_group(item))
            menu.addSeparator()
            act_rename = menu.addAction(t("browser.rename_group"))
            act_rename.triggered.connect(lambda: self._rename_group(item))
            act_delete_group = menu.addAction(t("browser.delete_group"))
            act_delete_group.triggered.connect(lambda: self._delete_group(item))

        elif obj_type in ("database",):
            act_query = menu.addAction(t("browser.new_query"))
            act_query.triggered.connect(lambda: self._open_query_tab(item))
            act_sql_file = menu.addAction(t("browser.run_sql_file"))
            act_sql_file.triggered.connect(lambda: self._run_sql_file(item))
            menu.addSeparator()
            act_new_db = menu.addAction(t("browser.new_database"))
            act_new_db.triggered.connect(lambda: self._new_database(item))
            act_drop_db = menu.addAction(t("browser.drop_database"))
            act_drop_db.triggered.connect(lambda: self._drop_database(item))
            menu.addSeparator()
            act_import = menu.addAction(t("browser.import_wizard"))
            act_import.triggered.connect(lambda: self._wizard_import(item))
            act_export = menu.addAction(t("browser.export_wizard"))
            act_export.triggered.connect(lambda: self._wizard_export(item))
            menu.addSeparator()
            act_refresh = menu.addAction(t("browser.refresh"))
            act_refresh.triggered.connect(lambda: self._refresh_database(item))
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "table":
            act_open = menu.addAction(t("browser.open_table"))
            act_open.triggered.connect(lambda: self._open_table(item))
            act_design = menu.addAction(t("browser.design_table"))
            act_design.triggered.connect(lambda: self._design_table(item))
            menu.addSeparator()
            act_new = menu.addAction(t("browser.new_table"))
            act_new.triggered.connect(lambda: self._new_table(item))
            act_drop = menu.addAction(t("browser.drop_table"))
            act_drop.triggered.connect(lambda: self._drop_table(item))
            act_truncate = menu.addAction(t("browser.truncate_table"))
            act_truncate.triggered.connect(lambda: self._truncate_table(item))
            act_empty = menu.addAction(t("browser.empty_table"))
            act_empty.triggered.connect(lambda: self._empty_table(item))
            menu.addSeparator()
            act_copy = menu.addAction(t("browser.copy_table"))
            act_copy.triggered.connect(lambda: self._copy_table(item))
            act_rename = menu.addAction(t("browser.rename"))
            act_rename.triggered.connect(lambda: self._rename_table(item))
            menu.addSeparator()
            act_import = menu.addAction(t("browser.import_wizard"))
            act_import.triggered.connect(lambda: self._wizard_import(item))
            act_export = menu.addAction(t("browser.export_wizard"))
            act_export.triggered.connect(lambda: self._wizard_export(item))
            menu.addSeparator()
            act_dict = menu.addAction(t("browser.data_dictionary"))
            act_dict.triggered.connect(lambda: self._open_data_dictionary(item))
            act_gen = menu.addAction(t("browser.generate_data"))
            act_gen.triggered.connect(lambda: self._open_data_generate(item))
            menu.addSeparator()
            act_dump = menu.addAction(t("browser.dump_sql"))
            act_dump.triggered.connect(lambda: self._dump_table_sql(item))
            act_perms = menu.addAction(t("browser.set_permissions"))
            act_perms.triggered.connect(lambda: self._set_table_permissions(item))
            # Profile submenu (ponytail: inline, no separate class)
            profile_menu = menu.addMenu(t("browser.open_with_profile"))
            act_save = profile_menu.addAction(t("browser.save_profile"))
            act_save.triggered.connect(lambda: self._save_table_profile(item))
            profile_menu.addSeparator()
            profiles = local_db.list_profiles(
                f"{data['connection_id']}/{data['database']}/{data['name']}"
            )
            if profiles:
                for p in profiles:
                    act = profile_menu.addAction(p["name"])
                    act.triggered.connect(lambda checked, pd=p: self._open_table_profile(item, pd))
            else:
                profile_menu.addAction(t("browser.profile_no_saved")).setEnabled(False)
            act_share = menu.addAction(t("browser.share"))
            act_share.triggered.connect(lambda: self._share_table(item))
            act_shortcut = menu.addAction(t("browser.create_shortcut"))
            act_shortcut.triggered.connect(lambda: self._create_table_shortcut(item))
            menu.addSeparator()
            maint_menu = menu.addMenu(t("browser.maintenance"))
            for op, label_key in _maintenance_actions(self._engine_of(data["connection_id"])):
                act = maint_menu.addAction(t(label_key))
                act.triggered.connect(lambda checked, o=op: self._run_maintenance_sql(item, o))
            if maint_menu.isEmpty():
                maint_menu.addAction(t("browser.maintenance_unsupported")).setEnabled(False)
            menu.addSeparator()
            act_reverse = menu.addAction(t("browser.reverse_to_model"))
            act_reverse.triggered.connect(lambda: self._reverse_to_model(item))
            act_bi = menu.addAction(t("browser.create_bi_workspace"))
            act_bi.triggered.connect(lambda: self._create_bi_workspace(item))
            menu.addSeparator()
            act_copy_to = menu.addAction(t("browser.copy_object_to"))
            act_copy_to.triggered.connect(lambda: self._copy_object_to(item))
            act_refresh = menu.addAction(t("browser.refresh"))
            act_refresh.triggered.connect(
                lambda: self._refresh_connection(item.parent() if item.parent() else item)
            )
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "view":
            act_open = menu.addAction(t("browser.open_view"))
            act_open.triggered.connect(lambda: self._open_view(item))
            act_design = menu.addAction(t("browser.design_view"))
            act_design.triggered.connect(lambda: self._design_view(item))
            menu.addSeparator()
            act_drop = menu.addAction(t("browser.drop_view"))
            act_drop.triggered.connect(lambda: self._drop_view(item))
            menu.addSeparator()
            act_copy_to = menu.addAction(t("browser.copy_object_to"))
            act_copy_to.triggered.connect(lambda: self._copy_object_to(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type in ("routine", "procedure", "function"):
            kind = "function" if obj_type == "function" else "procedure"
            act_open = menu.addAction(t(f"browser.open_{kind}"))
            act_open.triggered.connect(lambda k=kind: self._show_create_sql(item, k))
            menu.addSeparator()
            act_drop = menu.addAction(t(f"browser.drop_{kind}"))
            act_drop.triggered.connect(lambda: self._drop_routine(item))
            menu.addSeparator()
            act_copy_name = menu.addAction(t("browser.copy_name"))
            act_copy_name.triggered.connect(lambda: self._copy_object_name(item))
            act_copy_to = menu.addAction(t("browser.copy_object_to"))
            act_copy_to.triggered.connect(lambda: self._copy_object_to(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "trigger":
            act_open = menu.addAction(t("browser.open_trigger"))
            act_open.triggered.connect(lambda: self._show_create_sql(item, "trigger"))
            menu.addSeparator()
            act_drop = menu.addAction(t("browser.drop_trigger"))
            act_drop.triggered.connect(lambda: self._drop_trigger(item))
            menu.addSeparator()
            act_copy_name = menu.addAction(t("browser.copy_name"))
            act_copy_name.triggered.connect(lambda: self._copy_object_name(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "table_detail":
            act_refresh = menu.addAction(t("browser.refresh"))
            act_refresh.triggered.connect(lambda: self._refresh_node(item))
            menu.addSeparator()
            act_copy_name = menu.addAction(t("browser.copy_name"))
            act_copy_name.triggered.connect(lambda: self._copy_object_name(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type in ("column", "index", "constraint"):
            act_copy_name = menu.addAction(t("browser.copy_name"))
            act_copy_name.triggered.connect(lambda: self._copy_object_name(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "category":
            act_refresh = menu.addAction(t("browser.refresh"))
            act_refresh.triggered.connect(lambda: self._refresh_node(item))
            menu.addSeparator()
            act_props = menu.addAction(t("browser.properties"))
            act_props.triggered.connect(lambda: self._show_properties(item))

        elif obj_type == "query":
            act_open_q = menu.addAction(t("browser.open_query"))
            act_open_q.triggered.connect(lambda: self._open_saved_query(item))
            menu.addSeparator()
            act_rename_q = menu.addAction(t("browser.rename_query"))
            act_rename_q.triggered.connect(lambda: self._rename_query(item))
            act_delete_q = menu.addAction(t("browser.delete_query"))
            act_delete_q.triggered.connect(lambda: self._delete_query(item))

        menu.exec(self.viewport().mapToGlobal(pos))

    @Slot(QTreeWidgetItem, int)
    def _on_item_double_click(self, item: QTreeWidgetItem, column: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        obj_type = data.get("type")

        if obj_type == "connection":
            self._expand_connection(item)
        elif obj_type == "database":
            self._expand_database(item)
        elif obj_type == "category":
            self._open_category(item)
        elif obj_type == "table":
            self._expand_table_detail_for(item)
        elif obj_type == "table_detail":
            self._expand_table_detail(item)
        elif obj_type in (
            "index",
            "constraint",
            "column",
            "trigger",
            "procedure",
            "function",
            "view",
        ):
            self._open_object_tab(item)
        elif obj_type == "query":
            self._open_saved_query(item)

    def _open_category(self, item: QTreeWidgetItem) -> None:
        """Double-click on a category folder (e.g. 查询/表) to open its management panel."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        cat_key = data.get("category", "")
        parent_data = item.parent().data(0, Qt.ItemDataRole.UserRole)
        conn_id = parent_data.get("connection_id") if parent_data else ""
        db_name = parent_data.get("name") if parent_data else ""
        mw = self.window()

        if "queries" in cat_key:
            from open_navicat.ui.widgets.query_manager import QueryManagerWidget

            if hasattr(mw, "_workspace"):
                qm = QueryManagerWidget(conn_id, db_name, parent=mw._workspace)
                idx = mw._workspace.addTab(qm, t("sql_editor.query_manager_tab", database=db_name))
                mw._workspace.setCurrentIndex(idx)
        elif "tables" in cat_key:
            self._open_table_list(conn_id, db_name)

    def _open_table_list(self, conn_id: str, db_name: str) -> None:
        """Open a tab showing table list with metadata columns."""
        from PySide6.QtWidgets import QHeaderView, QTableWidget

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        mw = self.window()
        if not hasattr(mw, "_workspace"):
            return

        connector = connection_pool.get(conn_id)
        if not connector:
            return

        try:
            tables = pool_loop.run_until_complete(connector.list_tables_with_info(db_name))
        except Exception as e:
            logger.warning("_open_table_list failed: %s", e)
            tables = []

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel(t("browser.table_list_title", db=db_name)))
        toolbar.addStretch()
        refresh_btn = QPushButton(t("browser.refresh_short"))
        refresh_btn.clicked.connect(lambda: self._reload_table_list(conn_id, db_name, table_widget))
        toolbar.addWidget(refresh_btn)
        layout.addLayout(toolbar)

        # Table widget
        table_widget = QTableWidget(container)
        table_widget.setColumnCount(5)
        table_widget.setHorizontalHeaderLabels(
            [
                t("browser.col_name"),
                t("browser.col_auto_increment"),
                t("browser.col_update_date"),
                t("browser.col_data_length"),
                t("browser.col_engine"),
            ]
        )
        table_widget.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table_widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table_widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table_widget.setAlternatingRowColors(True)
        table_widget.doubleClicked.connect(
            lambda idx: self._open_table_from_list(table_widget, idx, conn_id, db_name)
        )
        table_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table_widget.customContextMenuRequested.connect(
            lambda pos: self._show_table_list_context_menu(pos, table_widget, conn_id, db_name)
        )

        self._populate_table_list(table_widget, tables)
        layout.addWidget(table_widget)

        idx = mw._workspace.addTab(container, t("browser.table_list_tab", db=db_name))
        mw._workspace.setCurrentIndex(idx)

    def _populate_table_list(self, table_widget: QTableWidget, tables: list[dict]) -> None:
        """Fill table widget with metadata rows."""
        table_widget.setRowCount(len(tables))
        for row, info in enumerate(tables):
            table_widget.setItem(row, 0, QTableWidgetItem(info["name"]))
            ai = info.get("auto_increment")
            table_widget.setItem(row, 1, QTableWidgetItem(str(ai) if ai else ""))
            table_widget.setItem(row, 2, QTableWidgetItem(info.get("update_time", "")))
            dl = info.get("data_length", 0)
            table_widget.setItem(row, 3, QTableWidgetItem(_fmt_bytes(dl) if dl else ""))
            table_widget.setItem(row, 4, QTableWidgetItem(info.get("engine", "")))

    def _reload_table_list(self, conn_id: str, db_name: str, table_widget: QTableWidget) -> None:
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        connector = connection_pool.get(conn_id)
        if not connector:
            return
        try:
            tables = pool_loop.run_until_complete(connector.list_tables_with_info(db_name))
            self._populate_table_list(table_widget, tables)
        except Exception as e:
            logger.warning("_reload_table_list failed: %s", e)

    def _show_table_list_context_menu(
        self, pos, table_widget: QTableWidget, conn_id: str, db_name: str
    ) -> None:
        """Right-click context menu for the table list panel."""
        row = table_widget.rowAt(pos.y())
        if row < 0:
            return
        name_item = table_widget.item(row, 0)
        if not name_item:
            return
        table_name = name_item.text()

        menu = QMenu(self)
        act_open = menu.addAction(t("browser.open_table"))
        act_open.triggered.connect(
            lambda: self._open_table_from_list(
                table_widget, table_widget.model().index(row, 0), conn_id, db_name
            )
        )
        act_design = menu.addAction(t("browser.design_table"))
        act_design.triggered.connect(
            lambda: self._design_table_from_list(table_name, conn_id, db_name)
        )
        menu.addSeparator()
        act_new = menu.addAction(t("browser.new_table"))
        act_new.triggered.connect(lambda: self._new_table_in_db(conn_id, db_name))
        act_drop = menu.addAction(t("browser.drop_table"))
        act_drop.triggered.connect(
            lambda: self._drop_table_from_list(table_name, conn_id, db_name, table_widget)
        )
        act_truncate = menu.addAction(t("browser.truncate_table"))
        act_truncate.triggered.connect(
            lambda: self._truncate_table_from_list(table_name, conn_id, db_name)
        )
        act_empty = menu.addAction(t("browser.empty_table"))
        act_empty.triggered.connect(
            lambda: self._empty_table_from_list(table_name, conn_id, db_name)
        )
        menu.addSeparator()
        act_rename = menu.addAction(t("browser.rename"))
        act_rename.triggered.connect(
            lambda: self._rename_table_from_list(table_name, conn_id, db_name, table_widget)
        )
        menu.addSeparator()
        act_dict = menu.addAction(t("browser.data_dictionary"))
        act_dict.triggered.connect(lambda: self._open_data_dictionary_from_list(conn_id, db_name))
        act_gen = menu.addAction(t("browser.generate_data"))
        act_gen.triggered.connect(
            lambda: self._open_table_tab_from_list(table_name, conn_id, db_name)
        )
        menu.addSeparator()
        # Maintenance submenu
        maint_menu = menu.addMenu(t("browser.maintenance"))
        for op, label_key in _maintenance_actions(self._engine_of(conn_id)):
            act = maint_menu.addAction(t(label_key))
            act.triggered.connect(
                lambda checked, o=op: self._maintenance(o, table_name, conn_id, db_name)
            )
        if maint_menu.isEmpty():
            maint_menu.addAction(t("browser.maintenance_unsupported")).setEnabled(False)
        menu.addSeparator()
        act_bi = menu.addAction(t("browser.create_bi_workspace"))
        act_bi.triggered.connect(
            lambda: self._create_bi_workspace_from_list(table_name, conn_id, db_name)
        )
        menu.addSeparator()
        act_refresh = menu.addAction(t("browser.refresh"))
        act_refresh.triggered.connect(
            lambda: self._reload_table_list(conn_id, db_name, table_widget)
        )

        menu.exec(table_widget.viewport().mapToGlobal(pos))

    def _design_table_from_list(self, table_name: str, conn_id: str, db_name: str) -> None:
        mw = self.window()
        from open_navicat.ui.widgets.table_designer import TableDesignerWidget

        designer = TableDesignerWidget(conn_id, db_name, table_name, parent=mw._workspace)
        idx = mw._workspace.addTab(designer, f"📐 {table_name}")
        mw._workspace.setCurrentIndex(idx)

    def _new_table_in_db(self, conn_id: str, db_name: str) -> None:
        mw = self.window()
        from open_navicat.ui.widgets.table_designer import TableDesignerWidget

        designer = TableDesignerWidget(conn_id, db_name, "", parent=mw._workspace)
        idx = mw._workspace.addTab(designer, t("design_table.default_title"))
        mw._workspace.setCurrentIndex(idx)

    def _drop_table_from_list(
        self, table_name: str, conn_id: str, db_name: str, table_widget: QTableWidget
    ) -> None:
        from PySide6.QtWidgets import QMessageBox

        ret = QMessageBox.warning(
            self.window(),
            t("browser.drop_table"),
            t("browser.drop_confirm", name=table_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if not connector:
            return
        try:
            pool_loop.run_until_complete(connector.execute(f"DROP TABLE `{table_name}`"))
            self._reload_table_list(conn_id, db_name, table_widget)
        except Exception as e:
            logger.warning("drop table failed: %s", e)

    def _truncate_table_from_list(self, table_name: str, conn_id: str, db_name: str) -> None:
        from PySide6.QtWidgets import QCheckBox, QMessageBox

        dlg = QMessageBox(self.window())
        dlg.setWindowTitle(t("browser.truncate_table"))
        dlg.setText(t("browser.truncate_confirm", name=table_name))
        cb = QCheckBox(t("browser.irreversible_confirm"), dlg)
        dlg.setCheckBox(cb)
        dlg.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dlg.setDefaultButton(QMessageBox.StandardButton.No)
        if dlg.exec() != QMessageBox.DialogCode.Accepted or not cb.isChecked():
            return
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if not connector:
            return
        engine = self._engine_of(conn_id)
        try:
            pool_loop.run_until_complete(
                connector.execute(f"TRUNCATE TABLE {quote_qualified(table_name, engine, db_name)}")
            )
        except Exception as e:
            logger.warning("truncate table failed: %s", e)

    def _run_maintenance_sql_from_list(
        self, table_name: str, conn_id: str, db_name: str, operation: str
    ) -> None:
        """Run a maintenance operation from the list view context menu."""
        self._maintenance(operation, table_name, conn_id, db_name)

    def _create_bi_workspace_from_list(self, table_name: str, conn_id: str, db_name: str) -> None:
        """Open BI workspace from list view context menu."""
        mw = self.window()
        if hasattr(mw, "_show_bi_dashboard"):
            mw._show_bi_dashboard()

    def _rename_table_from_list(
        self, old_name: str, conn_id: str, db_name: str, table_widget: QTableWidget
    ) -> None:
        from PySide6.QtWidgets import QInputDialog

        new_name, ok = QInputDialog.getText(
            self.window(), t("browser.rename_table"), t("browser.new_table_name"), text=old_name
        )
        if not ok or not new_name.strip() or new_name.strip() == old_name:
            return
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if not connector:
            return
        new = new_name.strip()
        engine = self._engine_of(conn_id)
        old_ref = quote_qualified(old_name, engine, db_name)
        try:
            pool_loop.run_until_complete(
                connector.execute(_rename_table_sql(engine, old_ref, old_name, new, db_name))
            )
            self._reload_table_list(conn_id, db_name, table_widget)
        except Exception as e:
            logger.warning("rename table failed: %s", e)

    def _open_data_dictionary_from_list(self, conn_id: str, db_name: str) -> None:
        mw = self.window()
        from open_navicat.ui.widgets.data_dictionary import DataDictionaryWidget

        panel = DataDictionaryWidget(conn_id, db_name, parent=mw._workspace)
        idx = mw._workspace.addTab(panel, t("tab.data_dictionary", db=db_name))
        mw._workspace.setCurrentIndex(idx)

    def _open_table_tab_from_list(self, table_name: str, conn_id: str, db_name: str) -> None:
        mw = self.window()
        if hasattr(mw, "open_table_tab"):
            mw.open_table_tab(conn_id, db_name, table_name)

    def _open_table_from_list(
        self, table_widget: QTableWidget, idx, conn_id: str, db_name: str
    ) -> None:
        """Double-click a row in table list to open the table data view."""
        name_item = table_widget.item(idx.row(), 0)
        if name_item:
            mw = self.window()
            if hasattr(mw, "open_table_tab"):
                mw.open_table_tab(conn_id, db_name, name_item.text())

    def _expand_connection(self, item: QTreeWidgetItem) -> None:
        """Fetch and display databases under a connection."""
        logger.info(">>> _expand_connection called")
        item.takeChildren()  # remove placeholder
        data = item.data(0, Qt.ItemDataRole.UserRole)
        conn_id = data["id"]
        logger.info("_expand_connection: conn_id=%s", conn_id)
        connector = connection_pool.get(conn_id)
        logger.info("_expand_connection: connector=%s", connector)
        if not connector:
            # 尝试用保存的连接信息重新连接
            saved_info = data.get("info")
            if saved_info:
                logger.info(
                    "_expand_connection: attempting reconnect with saved info id=%s host=%s",
                    saved_info.id,
                    saved_info.host,
                )
                ok = connection_pool.open(saved_info)
                logger.info("_expand_connection: reconnect result=%s", ok)
                if ok:
                    connector = connection_pool.get(conn_id)
                else:
                    item.setText(0, item.text(0) + " " + t("browser.disconnected"))
                    return
            else:
                item.setText(0, item.text(0) + " " + t("browser.disconnected"))
                logger.warning(
                    "_expand_connection: no saved info in tree data, keys=%s",
                    list(connection_pool._connectors.keys())
                    if hasattr(connection_pool, "_connectors")
                    else "N/A",
                )
                return

        # 复用 connection_pool 的事件循环，否则 aiomysql 报 "attached to a different loop"
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        try:
            dbs = pool_loop.run_until_complete(connector.list_databases())
        except Exception as e:
            logger.error("_expand_connection: list_databases failed: %s", e, exc_info=True)
            item.setText(0, item.text(0) + " " + t("browser.error"))
            return

        logger.info("_expand_connection: found %d databases", len(dbs))
        for db in dbs:
            db_item = QTreeWidgetItem(item)
            db_item.setText(0, db.name)
            db_item.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {
                    "type": "database",
                    "name": db.name,
                    "connection_id": conn_id,
                },
            )
            # Add sub-items placeholders
            for category_key in (
                "browser.category_tables",
                "browser.category_views",
                "browser.category_procedures",
                "browser.category_functions",
                "browser.category_triggers",
                "browser.category_queries",
            ):
                cat_item = QTreeWidgetItem(db_item)
                cat_item.setText(0, t(category_key))
                cat_item.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "type": "category",
                        "category": category_key,
                        "connection_id": conn_id,
                        "database": db.name,
                    },
                )

    def _expand_database(self, item: QTreeWidgetItem) -> None:
        """Populate one database's object categories.

        Listings are recorded into a :class:`Catalog` as they arrive, which is
        what makes the search box able to find an object that was never expanded
        by hand.
        """
        data = item.data(0, Qt.ItemDataRole.UserRole)
        conn_id = data["connection_id"]
        db_name = data["name"]
        connector = connection_pool.get(conn_id)
        if connector is None:
            return

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        catalog = self._catalog_for(conn_id, db_name)
        conn_name = self._connection_name(conn_id)

        for i in range(item.childCount()):
            cat_item = item.child(i)
            cat_data = cat_item.data(0, Qt.ItemDataRole.UserRole)
            cat_key = cat_data["category"]
            cat_item.takeChildren()

            if "queries" in cat_key:
                self._populate_saved_queries(cat_item, conn_id, db_name)
                continue

            objects = self._list_category(
                connector, pool_loop, cat_key, db_name, conn_id, conn_name, catalog
            )
            if not objects:
                # A category with nothing in it stays visible but plainly empty,
                # so the user can tell "none exist" from "not loaded".
                cat_item.setText(0, self._category_label(cat_key, 0))
                continue

            cat_item.setText(0, self._category_label(cat_key, len(objects)))
            for obj in objects:
                child = QTreeWidgetItem(cat_item)
                child.setText(0, obj.display)
                child.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {
                        "type": obj.kind.value,
                        "name": obj.name,
                        "parent": obj.parent,
                        "database": db_name,
                        "connection_id": conn_id,
                    },
                )
                if obj.kind is ObjectKind.TABLE:
                    self._add_table_children(child, conn_id, db_name, obj.name)

    def _category_label(self, cat_key: str, count: int) -> str:
        """Category row label, with its object count when it has one."""
        label = t(cat_key)
        return label if not count else f"{label}  ({count})"

    def _list_category(
        self, connector, pool_loop, cat_key, db_name, conn_id, conn_name, catalog
    ) -> list:
        """Fetch one category's objects and record them in the catalog."""
        try:
            if "tables" in cat_key:
                names = pool_loop.run_until_complete(connector.list_tables(db_name))
                catalog.add_all(
                    objects_from_names(
                        names,
                        ObjectKind.TABLE,
                        connection_id=conn_id,
                        connection_name=conn_name,
                        database=db_name,
                    )
                )
                return [
                    o
                    for o in catalog.objects
                    if o.kind is ObjectKind.TABLE and o.database == db_name
                ]
            if "views" in cat_key:
                names = pool_loop.run_until_complete(connector.list_views(db_name))
                catalog.add_all(
                    objects_from_names(
                        names,
                        ObjectKind.VIEW,
                        connection_id=conn_id,
                        connection_name=conn_name,
                        database=db_name,
                    )
                )
                return [
                    o
                    for o in catalog.objects
                    if o.kind is ObjectKind.VIEW and o.database == db_name
                ]
            if "procedures" in cat_key or "functions" in cat_key:
                routines = pool_loop.run_until_complete(connector.list_routines(db_name))
                refs = objects_from_routines(
                    routines,
                    connection_id=conn_id,
                    connection_name=conn_name,
                    database=db_name,
                )
                catalog.add_all(refs)
                wanted = ObjectKind.PROCEDURE if "procedures" in cat_key else ObjectKind.FUNCTION
                return [r for r in refs if r.kind is wanted]
            if "triggers" in cat_key:
                triggers = pool_loop.run_until_complete(connector.list_triggers(db_name))
                refs = objects_from_triggers(
                    triggers,
                    connection_id=conn_id,
                    connection_name=conn_name,
                    database=db_name,
                )
                catalog.add_all(refs)
                return refs
        except Exception as exc:  # noqa: BLE001 - one category failing must not stop the rest
            logger.warning("_expand_database: listing %s failed: %s", cat_key, exc)
        return []

    def _add_table_children(
        self, table_item: QTreeWidgetItem, conn_id: str, db_name: str, table_name: str
    ) -> None:
        """Show a table's columns, indexes and constraints beneath it.

        One ``get_table_info`` call covers all three, and it only runs when this
        particular table is expanded — indexing every table up front would cost a
        query per table.
        """
        for kind_key, kind in (
            ("browser.category_columns", ObjectKind.COLUMN),
            ("browser.category_indexes", ObjectKind.INDEX),
            ("browser.category_constraints", ObjectKind.CONSTRAINT),
        ):
            node = QTreeWidgetItem(table_item)
            node.setText(0, t(kind_key))
            node.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {
                    "type": "table_detail",
                    "kind": kind.value,
                    "table": table_name,
                    "database": db_name,
                    "connection_id": conn_id,
                },
            )
            placeholder = QTreeWidgetItem(node)
            placeholder.setText(0, "...")

    def _expand_table_detail(self, item: QTreeWidgetItem) -> None:
        """Load columns / indexes / constraints for one table node."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        conn_id = data["connection_id"]
        db_name = data["database"]
        table_name = data["table"]
        wanted = ObjectKind(data["kind"])

        connector = connection_pool.get(conn_id)
        if connector is None:
            return
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        item.takeChildren()
        try:
            info = pool_loop.run_until_complete(connector.get_table_info(db_name, table_name))
        except Exception as exc:  # noqa: BLE001 - metadata is best effort
            logger.warning("table detail for %s failed: %s", table_name, exc)
            return

        catalog = self._catalog_for(conn_id, db_name)
        all_refs = objects_from_table_info(
            info,
            connection_id=conn_id,
            connection_name=self._connection_name(conn_id),
            database=db_name,
        )
        # Index everything this one call returned, so searching for an index name
        # works even when the user only expanded the columns node.
        catalog.add_all(all_refs)
        for obj in [r for r in all_refs if r.kind is wanted]:
            child = QTreeWidgetItem(item)
            child.setText(0, obj.detail if obj.detail else obj.name)
            if obj.detail and wanted in (ObjectKind.INDEX, ObjectKind.CONSTRAINT):
                child.setText(0, f"{obj.name}  ({obj.detail})")
            child.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {
                    "type": obj.kind.value,
                    "name": obj.name,
                    "parent": table_name,
                    "database": db_name,
                    "connection_id": conn_id,
                },
            )

    def _populate_saved_queries(
        self, cat_item: QTreeWidgetItem, conn_id: str, db_name: str
    ) -> None:
        for query in local_db.list_queries(conn_id, db_name):
            child = QTreeWidgetItem(cat_item)
            child.setText(0, query["name"])
            child.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {
                    "type": "query",
                    "id": query["id"],
                    "name": query["name"],
                    "sql_text": query["sql_text"],
                    "database": db_name,
                    "connection_id": conn_id,
                },
            )

    # ---- catalog ----

    def _connection_name(self, conn_id: str) -> str:
        """Display name for a connection id, for search results."""
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            if item is None:
                continue
            for child in self._iter_items(item):
                data = child.data(0, Qt.ItemDataRole.UserRole)
                if data and data.get("type") == "connection" and data.get("id") == conn_id:
                    return child.text(0)
        return conn_id

    @staticmethod
    def _iter_items(root: QTreeWidgetItem):
        stack = [root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(node.child(i) for i in range(node.childCount()))

    def _catalog_for(self, conn_id: str, db_name: str) -> Catalog:
        """The (cached) object index for one database."""
        return self._catalogs.setdefault((conn_id, db_name), Catalog())

    def search_objects(self, query: str) -> dict[str, list]:
        """Search every indexed database; returns results grouped by connection."""
        if not query or len(query.strip()) < 2:
            return {}
        catalogs = [
            (self._connection_name(conn_id), catalog)
            for (conn_id, _db), catalog in self._catalogs.items()
        ]
        return search_across(catalogs, query)

    def _refresh_connection(self, item: QTreeWidgetItem) -> None:
        item.takeChildren()
        loading = QTreeWidgetItem(item)
        loading.setText(0, "Loading…")
        self._expand_connection(item)

    def _refresh_database(self, item: QTreeWidgetItem) -> None:
        item.takeChildren()
        for cat_key in (
            "browser.category_tables",
            "browser.category_views",
            "browser.category_routines",
            "browser.category_queries",
        ):
            cat_item = QTreeWidgetItem(item)
            cat_item.setText(0, t(cat_key))
            cat_item.setData(
                0,
                Qt.ItemDataRole.UserRole,
                {
                    "type": "category",
                    "category": cat_key,
                    "connection_id": item.data(0, Qt.ItemDataRole.UserRole).get(
                        "connection_id", ""
                    ),
                    "database": item.data(0, Qt.ItemDataRole.UserRole).get("name", ""),
                },
            )
        # Reload contents
        self._expand_database(item)

    def _remove_connection(self, item: QTreeWidgetItem) -> None:
        """Delete connection: close pool, delete from DB, remove from tree."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and "id" in data:
            connection_pool.close(data["id"])
            local_db.delete_connection(data["id"])
        root = self.invisibleRootItem()
        root.removeChild(item)

    def _disconnect_connection(self, item: QTreeWidgetItem) -> None:
        """Just disconnect from the server, keep the saved connection record."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and "id" in data:
            connection_pool.close(data["id"])
        # Update tree item to show disconnected state
        item.setText(0, item.text(0) + " " + t("browser.disconnected"))
        item.setExpanded(False)

    def _new_connection(self, _item: QTreeWidgetItem) -> None:
        """Open the new connection dialog from the context menu."""
        dialog = ConnectionDialog(self.window())
        if dialog.exec() == ConnectionDialog.DialogCode.Accepted:
            info = dialog.connection_info()
            ok = connection_pool.open(info)
            if ok:
                local_db.save_connection(info)
                self._load_saved_connections()
            else:
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.warning(
                    self.window(),
                    t("connection.conn_failed"),
                    t("prompt.conn_failed", host=f"{info.host}:{info.port}"),
                )

    # ---- group management ----

    def _new_connection_in_group(self, group_item: QTreeWidgetItem) -> None:
        """Open the new connection dialog, auto-assign to group."""
        dialog = ConnectionDialog(self.window())
        if dialog.exec() == ConnectionDialog.DialogCode.Accepted:
            info = dialog.connection_info()
            group_data = group_item.data(0, Qt.ItemDataRole.UserRole)
            info.group = group_data.get("name", "")
            ok = connection_pool.open(info)
            if ok:
                local_db.save_connection(info)
                self._load_saved_connections()
            else:
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.warning(
                    self.window(),
                    t("connection.conn_failed"),
                    t("prompt.conn_failed", host=f"{info.host}:{info.port}"),
                )

    def _set_connection_group(self, item: QTreeWidgetItem, group_name: str) -> None:
        """Assign connection to a group."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        conn_id = data.get("id", "")
        info = data.get("info") or local_db.get_connection(conn_id)
        if not info:
            return
        info.group = group_name
        local_db.save_connection(info)
        self._load_saved_connections()

    def _rename_group(self, group_item: QTreeWidgetItem) -> None:
        """Rename a connection group."""
        from PySide6.QtWidgets import QInputDialog

        data = group_item.data(0, Qt.ItemDataRole.UserRole)
        old_name = data.get("name", "")
        new_name, ok = QInputDialog.getText(
            self.window(),
            t("browser.rename_group"),
            t("browser.new_group_name"),
            text=old_name,
        )
        if ok and new_name and new_name != old_name:
            local_db.rename_group(old_name, new_name)
            self._load_saved_connections()

    def _delete_group(self, group_item: QTreeWidgetItem) -> None:
        """Delete a group (connections become ungrouped)."""
        from PySide6.QtWidgets import QMessageBox

        data = group_item.data(0, Qt.ItemDataRole.UserRole)
        name = data.get("name", "")
        reply = QMessageBox.question(
            self.window(),
            t("browser.delete_group"),
            t("browser.delete_group_confirm", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            local_db.delete_group(name)
            self._load_saved_connections()

    def _copy_connection(self, item: QTreeWidgetItem) -> None:
        """Duplicate an existing connection with a new name."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        saved_info = data.get("info") or local_db.get_connection(data.get("id", ""))
        if not saved_info:
            return
        from PySide6.QtWidgets import QInputDialog

        new_name, ok = QInputDialog.getText(
            self.window(),
            t("browser.copy_connection"),
            t("browser.new_connection_name"),
            text=f"{saved_info.name} (copy)",
        )
        if not ok or not new_name:
            return
        import uuid

        new_info = saved_info
        new_info.id = str(uuid.uuid4().hex[:8])
        new_info.name = new_name
        ok = connection_pool.open(new_info)
        if ok:
            local_db.save_connection(new_info)
            self._load_saved_connections()
        else:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self.window(),
                t("connection.conn_failed"),
                t("prompt.conn_failed", host=f"{new_info.host}:{new_info.port}"),
            )

    def _run_sql_file(self, item: QTreeWidgetItem) -> None:
        """Execute a .sql file against the selected connection/database."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        conn_id = data.get("connection_id") or data.get("id")
        database = data.get("name", "")
        if not conn_id:
            return
        from PySide6.QtWidgets import QFileDialog, QProgressDialog

        path, _ = QFileDialog.getOpenFileName(
            self.window(),
            t("browser.select_sql_file"),
            "",
            t("browser.sql_filter"),
        )
        if not path:
            return
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        if not content.strip():
            return
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        connector = connection_pool.get(conn_id)
        if not connector:
            return
        statements = [s.strip() for s in content.split(";") if s.strip()]
        progress = QProgressDialog(
            t("browser.executing_count", count=len(statements)),
            t("common.cancel"),
            0,
            len(statements),
            self.window(),
        )
        progress.setWindowTitle(t("browser.run_sql_file"))
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        errors = []
        for i, stmt in enumerate(statements):
            if progress.wasCanceled():
                break
            progress.setValue(i)
            try:
                if database:
                    pool_loop.run_until_complete(connector.execute(f"USE `{database}`"))
                pool_loop.run_until_complete(connector.execute(stmt))
            except Exception as e:
                errors.append(f"{t('browser.statement_number', n=i + 1)}: {e}")
        progress.setValue(len(statements))
        progress.close()
        if errors:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self.window(),
                t("browser.partial_failure"),
                t("browser.statement_errors", count=len(errors)) + "\n" + "\n".join(errors[:5]),
            )
        else:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.information(
                self.window(),
                t("browser.execution_complete"),
                t("browser.statements_executed", count=len(statements)),
            )

    def _toggle_favorite(self, item: QTreeWidgetItem) -> None:
        """Toggle the favorite (star) status of a connection."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        conn_id = data.get("id", data.get("connection_id", ""))
        db_name = data.get("name", data.get("database", ""))
        obj_type = data.get("type", "connection")
        obj_name = data.get("name", "")

        if local_db.is_favorite(conn_id, db_name, obj_type, obj_name):
            local_db.remove_favorite(conn_id, db_name, obj_type, obj_name)
            text = item.text(0)
            if text.startswith("⭐ "):
                item.setText(0, text[2:])
        else:
            local_db.add_favorite(conn_id, db_name, obj_type, obj_name)
            if not item.text(0).startswith("⭐ "):
                item.setText(0, "⭐ " + item.text(0))

    def _edit_connection(self, item: QTreeWidgetItem) -> None:
        """Open ConnectionDialog pre-filled with saved info, then update."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        saved_info = data.get("info") or local_db.get_connection(data.get("id", ""))
        if not saved_info:
            logger.warning("_edit_connection: no saved info for this connection")
            return

        dialog = ConnectionDialog(self.window(), info=saved_info)
        if dialog.exec() != ConnectionDialog.DialogCode.Accepted:
            return

        new_info = dialog.connection_info()
        logger.info("_edit_connection: updating id=%s name=%s", new_info.id, new_info.name)

        # Disconnect old (if connected), then (re)connect with new settings
        connection_pool.close(new_info.id)
        ok = connection_pool.open(new_info)
        if not ok:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self.window(),
                t("connection.conn_failed"),
                t("browser.connect_failed_new_config", host=new_info.host),
            )

        # Update tree item
        item.setText(0, new_info.display_name)
        item.setData(
            0,
            Qt.ItemDataRole.UserRole,
            {
                "type": "connection",
                "id": new_info.id,
                "info": new_info,
            },
        )
        item.setToolTip(0, new_info.dsn)

        # Persist
        local_db.save_connection(new_info)

        # Re-expand if was expanded
        if item.childCount() > 0:
            item.takeChildren()
            loading = QTreeWidgetItem(item)
            loading.setText(0, "Loading…")
            item.setExpanded(True)

    def _expand_table_detail_for(self, item: QTreeWidgetItem) -> None:
        """First double-click on a table fills in its detail nodes.

        Users expect the table to open its data grid, so this only populates the
        nodes when they are still placeholders; a second double-click opens the
        grid.
        """
        populated = False
        for i in range(item.childCount()):
            child = item.child(i)
            child_data = child.data(0, Qt.ItemDataRole.UserRole)
            if child_data and child_data.get("type") == "table_detail":
                if child.childCount() == 1:
                    placeholder = child.child(0).data(0, Qt.ItemDataRole.UserRole)
                    if placeholder is None:
                        self._expand_table_detail(child)
                populated = True
        if populated:
            item.setExpanded(True)
        self._open_table(item)

    def _open_object_tab(self, item: QTreeWidgetItem) -> None:
        """Open the data grid for a view, or the definition for other objects.

        A view holds rows, so it behaves like a table.  Indexes, constraints,
        triggers and routines have no grid: their definition is shown instead.
        """
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data.get("type") == "view":
            self._open_table(item)
            return
        name = data.get("name", "")
        parent = data.get("parent", "")
        label = f"{parent}.{name}" if parent else name
        self._show_definition(label, data)

    def _show_definition(self, label: str, data: dict) -> None:
        """Show what is known about an object the grid cannot display."""
        lines = [f"{t('browser.category_tables')}: {label}", ""]
        conn_id = data.get("connection_id", "")
        db_name = data.get("database", "")
        parent = data.get("parent", "")
        if parent:
            lines.append(f"table: {parent}")

        catalog = self._catalogs.get((conn_id, db_name))
        if catalog is not None:
            for obj in catalog.objects:
                if obj.name == data.get("name") and obj.parent == parent:
                    lines.append(f"kind: {obj.kind.value}")
                    if obj.detail:
                        lines.append(f"detail: {obj.detail}")
                    break

        window = self.window()
        if hasattr(window, "show_text_tab"):
            window.show_text_tab(label, "\n".join(lines))
            return
        QMessageBox.information(self.window(), label, "\n".join(lines))

    def _open_table(self, item: QTreeWidgetItem) -> None:
        """Signal to open table in workspace — handled by MainWindow."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data:
            mw = self.window()
            if hasattr(mw, "open_table_tab"):
                mw.open_table_tab(data["connection_id"], data["database"], data["name"])

    def _open_query_tab(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data:
            mw = self.window()
            if hasattr(mw, "open_query_tab"):
                conn_id = data.get("connection_id") or data.get("id", "")
                db_name = data.get("database") or data.get("name", "")
                mw.open_query_tab(conn_id, db_name)

    def _design_table(self, item: QTreeWidgetItem) -> None:
        """Open table designer for the selected table."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        mw = self.window()
        from open_navicat.ui.widgets.table_designer import TableDesignerWidget

        designer = TableDesignerWidget(
            data["connection_id"], data["database"], data["name"], parent=mw._workspace
        )
        idx = mw._workspace.addTab(designer, f"📐 {data['name']}")
        mw._workspace.setCurrentIndex(idx)

    def _open_data_dictionary(self, item: QTreeWidgetItem) -> None:
        """Open data dictionary for the table's database."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        mw = self.window()
        from open_navicat.ui.widgets.data_dictionary import DataDictionaryWidget

        conn_id = data.get("connection_id", "")
        db = data.get("database", "")
        if not conn_id or not db:
            return
        panel = DataDictionaryWidget(conn_id, db, parent=mw._workspace)
        idx = mw._workspace.addTab(panel, t("tab.data_dictionary", db=db))
        mw._workspace.setCurrentIndex(idx)

    def _open_data_generate(self, item: QTreeWidgetItem) -> None:
        """Open table viewer on the selected table for data generation."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        mw = self.window()
        if hasattr(mw, "open_table_tab"):
            mw.open_table_tab(data["connection_id"], data["database"], data["name"])

    def _truncate_table(self, item: QTreeWidgetItem) -> None:
        """Truncate the selected table with confirmation."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtCore import Qt as QtConst
        from PySide6.QtWidgets import QCheckBox, QMessageBox

        dlg = QMessageBox(self.window())
        dlg.setWindowTitle(t("browser.truncate_table"))
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setText(t("browser.truncate_confirm", name=data["name"]))

        layout = dlg.layout()
        confirm_cb = QCheckBox(t("browser.irreversible_confirm"))
        layout.addWidget(confirm_cb)

        btn_truncate = dlg.addButton(t("browser.truncate_btn"), QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = dlg.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)  # noqa: F841
        btn_truncate.setEnabled(False)
        confirm_cb.stateChanged.connect(
            lambda state: btn_truncate.setEnabled(state == QtConst.CheckState.Checked.value)
        )

        dlg.exec()
        if dlg.clickedButton() != btn_truncate:
            return

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(data["connection_id"])
        if connector:
            engine = self._engine_of(data["connection_id"])
            pool_loop.run_until_complete(
                connector.execute(
                    f"TRUNCATE TABLE {quote_qualified(data['name'], engine, data['database'])}"
                )
            )

    def _empty_table(self, item: QTreeWidgetItem) -> None:
        """Empty table by deleting all rows (DELETE WHERE 1=1) with confirmation."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtCore import Qt as QtConst
        from PySide6.QtWidgets import QCheckBox, QMessageBox

        dlg = QMessageBox(self.window())
        dlg.setWindowTitle(t("browser.empty_table"))
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setText(t("browser.empty_confirm", name=data["name"]))

        layout = dlg.layout()
        confirm_cb = QCheckBox(t("browser.irreversible_confirm"))
        layout.addWidget(confirm_cb)

        btn_empty = dlg.addButton(t("browser.empty_btn"), QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = dlg.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)  # noqa: F841
        btn_empty.setEnabled(False)
        confirm_cb.stateChanged.connect(
            lambda state: btn_empty.setEnabled(state == QtConst.CheckState.Checked.value)
        )

        dlg.exec()
        if dlg.clickedButton() != btn_empty:
            return

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(data["connection_id"])
        if connector:
            try:
                pool_loop.run_until_complete(
                    connector.execute(f"DELETE FROM `{data['database']}`.`{data['name']}`")
                )
                QMessageBox.information(
                    self.window(),
                    t("common.success"),
                    t("browser.empty_success", name=data["name"]),
                )
            except Exception as e:
                QMessageBox.warning(
                    self.window(), t("common.error"), t("browser.empty_failed", error=e)
                )

    def _empty_table_from_list(self, table_name: str, conn_id: str, db_name: str) -> None:
        """Empty table from list view context menu."""
        from PySide6.QtCore import Qt as QtConst
        from PySide6.QtWidgets import QCheckBox, QMessageBox

        dlg = QMessageBox(self.window())
        dlg.setWindowTitle(t("browser.empty_table"))
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setText(t("browser.empty_confirm", name=table_name))

        layout = dlg.layout()
        confirm_cb = QCheckBox(t("browser.irreversible_confirm"))
        layout.addWidget(confirm_cb)

        btn_empty = dlg.addButton(t("browser.empty_btn"), QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = dlg.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)  # noqa: F841
        btn_empty.setEnabled(False)
        confirm_cb.stateChanged.connect(
            lambda state: btn_empty.setEnabled(state == QtConst.CheckState.Checked.value)
        )

        dlg.exec()
        if dlg.clickedButton() != btn_empty:
            return

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if connector:
            try:
                pool_loop.run_until_complete(
                    connector.execute(f"DELETE FROM `{db_name}`.`{table_name}`")
                )
                QMessageBox.information(
                    self.window(), t("common.success"), t("browser.empty_success", name=table_name)
                )
            except Exception as e:
                QMessageBox.warning(
                    self.window(), t("common.error"), t("browser.empty_failed", error=e)
                )

    def _drop_table(self, item: QTreeWidgetItem) -> None:
        """Drop the selected table with FK check and confirmation."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtCore import Qt as QtConst
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QMessageBox

        dlg = QMessageBox(self.window())
        dlg.setWindowTitle(t("browser.drop_table"))
        dlg.setIcon(QMessageBox.Icon.Warning)
        dlg.setText(t("browser.drop_confirm", name=data["name"]))

        layout = dlg.layout()
        fk_combo = QComboBox()
        fk_combo.addItems(
            [t("browser.fk_default"), t("browser.fk_enable"), t("browser.fk_disable")]
        )
        fk_label = QLabel(t("browser.fk_check"))
        confirm_cb = QCheckBox(t("browser.irreversible_confirm"))
        layout.addWidget(fk_label)
        layout.addWidget(fk_combo)
        layout.addWidget(confirm_cb)

        btn_delete = dlg.addButton(t("browser.delete_btn"), QMessageBox.ButtonRole.AcceptRole)
        btn_cancel = dlg.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)  # noqa: F841
        btn_delete.setEnabled(False)
        confirm_cb.stateChanged.connect(
            lambda state: btn_delete.setEnabled(state == QtConst.CheckState.Checked.value)
        )

        dlg.exec()
        if dlg.clickedButton() != btn_delete:
            return

        fk_mode = fk_combo.currentIndex()
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(data["connection_id"])
        if connector:
            if fk_mode == 2:
                pool_loop.run_until_complete(connector.execute("SET FOREIGN_KEY_CHECKS = 0"))
            pool_loop.run_until_complete(
                connector.execute(f"DROP TABLE `{data['database']}`.`{data['name']}`")
            )
            if fk_mode == 2:
                pool_loop.run_until_complete(connector.execute("SET FOREIGN_KEY_CHECKS = 1"))
            parent = item.parent()
            if parent:
                parent.removeChild(item)

    # ---- saved queries ----

    def _open_saved_query(self, item: QTreeWidgetItem) -> None:
        """Open a saved query in the SQL editor."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        mw = self.window()
        if hasattr(mw, "open_query_tab"):
            mw.open_query_tab(
                data["connection_id"],
                data["database"],
                data.get("sql_text", ""),
                query_id=data.get("id", 0),
            )

    def _rename_query(self, item: QTreeWidgetItem) -> None:
        """Rename a saved query."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QInputDialog, QLineEdit

        name, ok = QInputDialog.getText(
            self.window(),
            t("browser.rename_query"),
            t("common.rename_prompt"),
            QLineEdit.EchoMode.Normal,
            data.get("name", ""),
        )
        if ok and name:
            name = name.strip()
            local_db.rename_query(data["id"], name)
            item.setText(0, name)
            data["name"] = name
            item.setData(0, Qt.ItemDataRole.UserRole, data)

    def _delete_query(self, item: QTreeWidgetItem) -> None:
        """Delete a saved query."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            self.window(),
            t("browser.delete_query"),
            t("browser.delete_query_confirm", name=data.get("name", "")),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            local_db.delete_query(data["id"])
            parent = item.parent()
            if parent:
                parent.removeChild(item)

    # ---- new context menu actions ----

    def _wizard_import(self, item: QTreeWidgetItem) -> None:
        """Import connections from any supported tool's export file.

        The old handler read a bare JSON array of pre-shaped connection fields,
        which is OpenNavicat's own export and nothing else — DBeaver, Navicat,
        DataGrip and the two Redis clients all write different layouts, so they
        were rejected as "import failed".  The format is now sniffed from the
        file and every source goes through one parser registry.
        """
        self.import_connections()

    def _ask_dbx_passphrase(self) -> str | None:
        """Ask for the passphrase of a DBX export, or None when cancelled."""
        from PySide6.QtWidgets import QInputDialog, QLineEdit

        text, ok = QInputDialog.getText(
            self.window(),
            t("browser.import_passphrase_title"),
            t("browser.import_passphrase_prompt"),
            QLineEdit.EchoMode.Password,
        )
        return text if ok else None

    def import_connections(self, fmt: str = "auto", path: str = "", passphrase: str = "") -> int:
        """Import connections from one export file and refresh the tree.

        Returns how many profiles were saved.  Structured ``ValueError``s from
        the parsers are shown as-is: they say which field or driver was
        unsupported, which is the only useful thing a user can act on.  A DBX
        export may be passphrase-protected, so the single passphrase error path
        re-prompts once instead of dead-ending the import.
        """
        from open_navicat.services.connection_import import import_file, save_imported

        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, t("browser.import_connection"), "", t("browser.import_filters")
            )
            if not path:
                return 0
        try:
            parsed = import_file(path, fmt=fmt, passphrase=passphrase)
        except ValueError as exc:
            if "passphrase" in str(exc):
                entered = self._ask_dbx_passphrase()
                if entered is None:
                    return 0
                return self.import_connections(fmt, path, entered)
            QMessageBox.critical(self, t("browser.import_failed"), str(exc))
            return 0
        except OSError as exc:
            QMessageBox.critical(self, t("browser.import_failed"), str(exc))
            return 0

        if not parsed.ok and not parsed.skipped:
            QMessageBox.information(
                self, t("browser.import_failed"), t("browser.import_nothing_found")
            )
            return 0
        outcomes = save_imported(parsed.connections, store=local_db)
        saved = [o for o in outcomes if o.status == "saved"]
        duplicates = [o for o in outcomes if o.status == "duplicate"]
        failed = [o for o in outcomes if o.status == "failed"]
        self._load_saved_connections()

        detail = t("browser.import_result_detail", saved=len(saved), duplicate=len(duplicates))
        if failed:
            detail += "\n" + t("browser.import_result_failed", count=len(failed))
            detail += "\n" + "\n".join(f"{o.connection.name}: {o.detail}" for o in failed)
        if parsed.skipped:
            detail += "\n" + t("browser.import_result_skipped", count=len(parsed.skipped))
        notes = sorted({o.connection.note for o in saved if o.connection.note})
        if notes:
            detail += "\n\n" + "\n".join(notes)
        QMessageBox.information(self, t("browser.import_success"), detail)
        return len(saved)

    def export_connections_file(self) -> str:
        """Ask where to save, then write every saved profile there.

        Returns ``"<count>:<path>"`` on success and ``""`` when cancelled or
        when the write failed, so a menu handler can report either.
        """
        from open_navicat.services.connection_import import export_connections

        connections = local_db.list_connections()
        if not connections:
            QMessageBox.information(
                self, t("browser.export_connection"), t("browser.export_nothing")
            )
            return ""
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("browser.export_connection"),
            "opennavicat-connections.json",
            t("browser.json_filter"),
        )
        if not path:
            return ""
        try:
            count = export_connections(connections, path)
        except OSError as exc:
            QMessageBox.critical(self, t("browser.export_failed"), str(exc))
            return ""
        QMessageBox.information(
            self, t("browser.export_success"), t("browser.export_success_detail", path=path)
        )
        return f"{count}:{path}"

    def _wizard_export(self, item: QTreeWidgetItem) -> None:
        """Export connection config to JSON file."""
        import json

        from PySide6.QtWidgets import QFileDialog, QMessageBox

        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data or data.get("type") != "connection":
            return
        from open_navicat.dal.local_config import local_db

        info = local_db.get_connection(data["id"])
        if not info:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, t("browser.export_connection"), f"{info.name}.json", t("browser.json_filter")
        )
        if not path:
            return
        try:
            cfg = {
                "name": info.name,
                "host": info.host,
                "port": info.port,
                "user": info.user,
                "password": info.password,
                "database": info.database,
                "charset": info.charset,
                "use_ssh": info.use_ssh,
                "ssh_host": info.ssh_host,
                "ssh_port": info.ssh_port,
                "ssh_user": info.ssh_user,
                "ssh_password": info.ssh_password,
                "ssh_key_file": info.ssh_key_file,
                "use_ssl": info.use_ssl,
                "ssl_ca": info.ssl_ca,
                "ssl_cert": info.ssl_cert,
                "ssl_key": info.ssl_key,
                "color": info.color,
                "group": info.group,
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
            QMessageBox.information(
                self, t("browser.export_success"), t("browser.export_success_detail", path=path)
            )
        except Exception as e:
            QMessageBox.critical(self, t("browser.export_failed"), str(e))

    def _new_database(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self.window(), t("browser.new_database"), t("browser.db_name_label")
        )
        if ok and name:
            data = item.data(0, Qt.ItemDataRole.UserRole)
            connector = connection_pool.get(data["connection_id"])
            if connector:
                from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

                pool_loop = _pool_loop_getter()

                pool_loop.run_until_complete(connector.execute(f"CREATE DATABASE `{name.strip()}`"))
                self._refresh_connection(item.parent() if item.parent() else item)

    def _drop_database(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QMessageBox

        data = item.data(0, Qt.ItemDataRole.UserRole)
        reply = QMessageBox.question(
            self.window(),
            t("browser.drop_database"),
            t("browser.confirm_drop_db", name=data["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            connector = connection_pool.get(data["connection_id"])
            if connector:
                from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

                pool_loop = _pool_loop_getter()

                pool_loop.run_until_complete(connector.execute(f"DROP DATABASE `{data['name']}`"))
                parent = item.parent()
                if parent:
                    parent.removeChild(item)

    def _new_table(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        mw = self.window()
        if hasattr(mw, "_workspace") and data:
            from open_navicat.ui.widgets.table_designer import TableDesignerWidget

            designer = TableDesignerWidget(
                data["connection_id"], data["database"], "", parent=mw._workspace
            )
            idx = mw._workspace.addTab(designer, t("browser.new_table"))
            mw._workspace.setCurrentIndex(idx)

    def _copy_table(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox

        data = item.data(0, Qt.ItemDataRole.UserRole)
        name, ok = QInputDialog.getText(
            self.window(),
            t("browser.copy_table"),
            t("browser.new_table_name"),
            text=f"{data['name']}_copy",
        )
        if ok and name:
            connector = connection_pool.get(data["connection_id"])
            if connector:
                from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

                pool_loop = _pool_loop_getter()

                try:
                    pool_loop.run_until_complete(
                        connector.execute(
                            f"CREATE TABLE `{data['database']}`.`{name.strip()}` LIKE `{data['database']}`.`{data['name']}`"
                        )
                    )
                except Exception as e:
                    QMessageBox.warning(self.window(), t("common.error"), str(e))

    def _rename_table(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox

        data = item.data(0, Qt.ItemDataRole.UserRole)
        new_name, ok = QInputDialog.getText(
            self.window(), t("browser.rename_table"), t("common.rename_prompt"), text=data["name"]
        )
        if ok and new_name and new_name != data["name"]:
            connector = connection_pool.get(data["connection_id"])
            if connector:
                from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

                pool_loop = _pool_loop_getter()

                try:
                    engine = self._engine_of(data["connection_id"])
                    pool_loop.run_until_complete(
                        connector.execute(
                            _rename_table_sql(
                                engine,
                                quote_qualified(data["name"], engine, data["database"]),
                                data["name"],
                                new_name.strip(),
                                data["database"],
                            )
                        )
                    )
                    item.setText(0, new_name.strip())
                except Exception as e:
                    QMessageBox.warning(self.window(), t("common.error"), str(e))

    def _dump_table_sql(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QFileDialog

        from open_navicat.services.metadata_service import metadata_service

        data = item.data(0, Qt.ItemDataRole.UserRole)
        path, _ = QFileDialog.getSaveFileName(
            self.window(),
            t("browser.dump_sql"),
            f"{data['name']}.sql",
            t("browser.sql_filter_only"),
        )
        if not path:
            return
        connector = connection_pool.get(data["connection_id"])
        if connector:
            try:
                ddl = metadata_service.get_create_table_sql(
                    data["connection_id"], data["database"], data["name"]
                )
                if ddl:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(f"-- Dump table `{data['name']}`\n{ddl};\n")
            except Exception as e:
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.warning(self.window(), t("common.error"), str(e))

    def _set_table_permissions(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QTextEdit, QVBoxLayout

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()

        dlg = QDialog(self.window())
        dlg.setWindowTitle(t("browser.permissions_title"))
        dlg.resize(600, 400)
        layout = QVBoxLayout(dlg)
        text_area = QTextEdit()
        text_area.setReadOnly(True)
        layout.addWidget(text_area)
        sql_input = QLineEdit()
        sql_input.setPlaceholderText(t("browser.permissions_sql_placeholder"))
        layout.addWidget(sql_input)
        btn_layout = QHBoxLayout()
        btn_refresh = QPushButton(t("browser.permissions_refresh"))
        btn_exec = QPushButton(t("browser.permissions_execute"))
        btn_close = QPushButton(t("common.close"))
        btn_layout.addWidget(btn_refresh)
        btn_layout.addWidget(btn_exec)
        btn_layout.addWidget(btn_close)
        layout.addLayout(btn_layout)

        conn_id = data.get("connection_id", "")
        connector = connection_pool.get(conn_id)

        def refresh() -> None:
            if not connector:
                return
            try:
                result = pool_loop.run_until_complete(
                    connector.execute("SHOW GRANTS FOR CURRENT_USER")
                )
                text_area.setText("\n".join(str(r[0]) for r in (result.rows or [])))
            except Exception as e:
                text_area.setText(str(e))

        def execute_sql() -> None:
            sql = sql_input.text().strip()
            if not sql or not connector:
                return
            try:
                pool_loop.run_until_complete(connector.execute(sql))
                QMessageBox.information(dlg, t("common.success"), t("browser.permissions_executed"))
                refresh()
            except Exception as e:
                QMessageBox.warning(dlg, t("common.error"), str(e))

        btn_refresh.clicked.connect(refresh)
        btn_exec.clicked.connect(execute_sql)
        btn_close.clicked.connect(dlg.accept)
        refresh()
        dlg.exec()

    def _reverse_to_model(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        mw = self.window()
        if hasattr(mw, "_show_model_designer") and data:
            mw._show_model_designer()

    def _create_bi_workspace(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        mw = self.window()
        if hasattr(mw, "_show_bi_dashboard") and data:
            mw._show_bi_dashboard()

    def _save_table_profile(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self.window(), t("browser.save_profile"), t("browser.profile_save_hint")
        )
        if ok and name.strip():
            local_db.save_profile(
                {
                    "name": name.strip(),
                    "conn_id": data["connection_id"],
                    "database": data["database"],
                    "table": data["name"],
                    "columns": [],
                    "sort": [],
                    "filter": "",
                }
            )
            QMessageBox.information(self.window(), t("common.success"), t("browser.profile_saved"))

    def _open_table_profile(self, item: QTreeWidgetItem, profile: dict) -> None:
        mw = self.window()
        if hasattr(mw, "open_table_tab"):
            mw.open_table_tab(profile["conn_id"], profile["database"], profile["table"])

    def _share_table(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QApplication

        uri = f"opennavicat://{data['connection_id']}/{data['database']}/{data['name']}"
        QApplication.clipboard().setText(uri)
        QMessageBox.information(self.window(), t("browser.share"), t("browser.share_copied"))

    def _create_table_shortcut(self, item: QTreeWidgetItem) -> None:
        import os
        import platform
        import sys

        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        table = data["name"]
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        exe = sys.executable or "opennavicat"
        args = f"data browse {data['connection_id']}.{data['database']}.{table}"
        if platform.system() == "Windows":
            path = os.path.join(desktop, f"opennavicat_{table}.bat")
            with open(path, "w") as f:
                f.write(f'@echo off\n"{exe}" {args}\n')
        else:
            path = os.path.join(desktop, f"opennavicat_{table}.desktop")
            with open(path, "w") as f:
                f.write(
                    f"[Desktop Entry]\nType=Application\nName=OpenNavicat - {table}\nExec={exe} {args}\n"
                )
            os.chmod(path, 0o755)
        QMessageBox.information(
            self.window(), t("browser.create_shortcut"), t("browser.shortcut_created")
        )

    def open_table_tab(self, conn_id: str, database: str, table: str) -> None:
        """Open a data viewer tab for a table."""
        mw = self.window()
        if hasattr(mw, "open_table_tab"):
            mw.open_table_tab(conn_id, database, table)

    def _open_view(self, item: QTreeWidgetItem) -> None:
        """Open view data — reuse open_table_tab since it's read-only."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data:
            mw = self.window()
            if hasattr(mw, "open_table_tab"):
                mw.open_table_tab(data["connection_id"], data["database"], data["name"])

    def _design_view(self, item: QTreeWidgetItem) -> None:
        """Open view designer — reuses table designer for now."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        mw = self.window()
        if hasattr(mw, "_workspace") and data:
            from open_navicat.ui.widgets.table_designer import TableDesignerWidget

            designer = TableDesignerWidget(
                data["connection_id"], data["database"], data["name"], parent=mw._workspace
            )
            idx = mw._workspace.addTab(designer, f"📐 {data['name']}")
            mw._workspace.setCurrentIndex(idx)

    def _drop_view(self, item: QTreeWidgetItem) -> None:
        from PySide6.QtWidgets import QMessageBox

        data = item.data(0, Qt.ItemDataRole.UserRole)
        reply = QMessageBox.question(
            self.window(),
            t("browser.drop_view"),
            t("browser.confirm_drop_view", name=data["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            connector = connection_pool.get(data["connection_id"])
            if connector:
                from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

                pool_loop = _pool_loop_getter()

                pool_loop.run_until_complete(
                    connector.execute(f"DROP VIEW IF EXISTS `{data['database']}`.`{data['name']}`")
                )
                parent = item.parent()
                if parent:
                    parent.removeChild(item)

    def _loop(self):
        """The pool's asyncio loop — never the possibly-None module global."""
        from open_navicat.dal.connection_pool import _get_loop

        return _get_loop()

    def _engine_of(self, conn_id: str) -> str:
        """Engine slug of a pooled connection (mysql when unknown)."""
        connector = connection_pool.get(conn_id)
        info = getattr(connector, "_info", None)
        return getattr(info, "engine", "") or "mysql"

    def _open_function(self, item: QTreeWidgetItem) -> None:
        """Open a function's CREATE statement (kept for the legacy routine node)."""
        self._show_create_sql(item, "function")

    def _open_procedure(self, item: QTreeWidgetItem) -> None:
        """Open a procedure's CREATE statement."""
        self._show_create_sql(item, "procedure")

    def _open_trigger(self, item: QTreeWidgetItem) -> None:
        """Open a trigger's CREATE statement."""
        self._show_create_sql(item, "trigger")

    def _show_create_sql(self, item: QTreeWidgetItem, kind: str) -> None:
        """Show an object's definition as a query tab, engine-aware.

        ``SHOW CREATE`` is MySQL-only; every other engine gets the catalogue
        query that returns the same thing instead of a guaranteed syntax error.
        """
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        mw = self.window()
        if not hasattr(mw, "open_query_tab"):
            return
        engine = self._engine_of(data["connection_id"])
        database = data["database"]
        name = data["name"].split(" (")[0]  # strip the type suffix list_routines adds
        ref = quote_qualified(name, engine, database)
        lit = quote_literal(name)
        sql: str | None = None
        if kind in ("procedure", "function"):
            if engine in ("mysql", "mariadb"):
                sql = f"SHOW CREATE {kind.upper()} {ref};\n"
            elif engine == "postgresql":
                sql = (
                    "SELECT pg_get_functiondef(p.oid)\n"
                    "FROM pg_proc p\n"
                    "JOIN pg_namespace n ON n.oid = p.pronamespace\n"
                    f"WHERE p.proname = {lit} AND n.nspname = {quote_literal(database)};\n"
                )
            elif engine == "sqlserver":
                sql = (
                    "SELECT m.definition\n"
                    "FROM sys.sql_modules m\n"
                    "JOIN sys.objects o ON o.object_id = m.object_id\n"
                    f"WHERE o.name = {lit};\n"
                )
        elif kind == "trigger":
            if engine in ("mysql", "mariadb"):
                sql = f"SHOW CREATE TRIGGER {ref};\n"
            elif engine == "postgresql":
                sql = f"SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = {lit};\n"
            elif engine == "sqlite":
                sql = (
                    "SELECT sql FROM sqlite_master\n" f"WHERE type = 'trigger' AND name = {lit};\n"
                )
            elif engine == "sqlserver":
                sql = (
                    "SELECT m.definition\n"
                    "FROM sys.sql_modules m\n"
                    "JOIN sys.triggers t ON t.object_id = m.object_id\n"
                    f"WHERE t.name = {lit};\n"
                )
        if sql is None:
            QMessageBox.information(
                self.window(),
                t("browser.properties"),
                t("browser.definition_unsupported", kind=kind, engine=engine),
            )
            return
        mw.open_query_tab(data["connection_id"], database, sql)

    def _drop_routine(self, item: QTreeWidgetItem) -> None:
        """Drop a procedure or function — the verb comes from the node type.

        The old code always emitted ``DROP PROCEDURE`` (wrong verb for function
        nodes) with hard-coded MySQL backticks on every engine.
        """
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind = "function" if data.get("type") == "function" else "procedure"
        reply = QMessageBox.question(
            self.window(),
            t(f"browser.drop_{kind}"),
            t("browser.confirm_drop_routine", name=data["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        connector = connection_pool.get(data["connection_id"])
        if not connector:
            return
        engine = self._engine_of(data["connection_id"])
        name = data["name"].split(" (")[0]  # strip the type suffix list_routines adds
        sql = f"DROP {kind.upper()} IF EXISTS {quote_qualified(name, engine, data['database'])}"
        try:
            self._loop().run_until_complete(connector.execute(sql))
        except Exception as exc:  # noqa: BLE001 - surface the database's own error
            QMessageBox.warning(self.window(), t("common.error"), str(exc))
            return
        parent = item.parent()
        if parent:
            parent.removeChild(item)

    def _drop_trigger(self, item: QTreeWidgetItem) -> None:
        """Drop a trigger — MySQL/SQLite need no table, PG/SQL Server do."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        reply = QMessageBox.question(
            self.window(),
            t("browser.drop_trigger"),
            t("browser.confirm_drop_trigger", name=data["name"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        connector = connection_pool.get(data["connection_id"])
        if not connector:
            return
        engine = self._engine_of(data["connection_id"])
        name = data["name"]
        table = data.get("parent") or ""
        if engine in ("mysql", "mariadb"):
            sql = f"DROP TRIGGER IF EXISTS {quote_qualified(name, engine, data['database'])}"
        elif engine == "postgresql":
            if not table:
                QMessageBox.warning(
                    self.window(), t("common.error"), t("browser.trigger_needs_table")
                )
                return
            sql = (
                f"DROP TRIGGER IF EXISTS {quote_identifier(name, engine)} "
                f"ON {quote_qualified(table, engine, data['database'])}"
            )
        elif engine == "sqlserver":
            if not table:
                QMessageBox.warning(
                    self.window(), t("common.error"), t("browser.trigger_needs_table")
                )
                return
            sql = (
                f"DROP TRIGGER IF EXISTS {quote_qualified(name, engine, table)} "
                f"ON {quote_qualified(table, engine, data['database'])}"
            )
        elif engine == "sqlite":
            sql = f"DROP TRIGGER IF EXISTS {quote_identifier(name, engine)}"
        else:
            QMessageBox.information(
                self.window(),
                t("browser.properties"),
                t("browser.definition_unsupported", kind="trigger", engine=engine),
            )
            return
        try:
            self._loop().run_until_complete(connector.execute(sql))
        except Exception as exc:  # noqa: BLE001 - surface the database's own error
            QMessageBox.warning(self.window(), t("common.error"), str(exc))
            return
        parent = item.parent()
        if parent:
            parent.removeChild(item)

    def _copy_object_name(self, item: QTreeWidgetItem) -> None:
        """Copy the node's object name to the clipboard."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        QApplication.clipboard().setText(data.get("name", ""))

    def _refresh_node(self, item: QTreeWidgetItem) -> None:
        """Re-expand a node in place (context menu refresh)."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        if data.get("type") == "table_detail":
            self._expand_table_detail(item)
            return
        parent = item.parent()
        if parent and data.get("type") == "category":
            self._refresh_database(parent)
        else:
            self._refresh_connection(item)

    def _run_maintenance_sql(self, item: QTreeWidgetItem, operation: str) -> None:
        """Run one maintenance statement for a table, engine-aware."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        self._maintenance(operation, data["name"], data["connection_id"], data["database"])

    def _maintenance(self, operation: str, table: str, conn_id: str, database: str) -> None:
        """Build and run the maintenance statement this engine supports."""
        connector = connection_pool.get(conn_id)
        if not connector:
            return
        op = operation.lower()
        engine = self._engine_of(conn_id)
        sql = _maintenance_sql(engine, op, database, table)
        if sql is None:
            QMessageBox.warning(
                self.window(),
                t("common.error"),
                t("browser.maintenance_unsupported", operation=op, engine=engine),
            )
            return
        try:
            self._loop().run_until_complete(connector.execute(sql))
            QMessageBox.information(
                self.window(),
                t("common.success"),
                t("browser.maintenance_success", operation=op, table=table),
            )
        except Exception as exc:  # noqa: BLE001 - surface the database's own error
            QMessageBox.warning(
                self.window(),
                t("common.error"),
                t("browser.maintenance_failed", operation=op, error=exc),
            )

    def _check_table(self, item: QTreeWidgetItem) -> None:
        self._run_maintenance_sql(item, "check")

    def _optimize_table(self, item: QTreeWidgetItem) -> None:
        self._run_maintenance_sql(item, "optimize")

    def _repair_table(self, item: QTreeWidgetItem) -> None:
        self._run_maintenance_sql(item, "repair")

    def _analyze_table(self, item: QTreeWidgetItem) -> None:
        self._run_maintenance_sql(item, "analyze")

    def _copy_object_to(self, item: QTreeWidgetItem) -> None:
        """Copy table/view to another database on the same connection."""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        name = data.get("name", "")
        database = data.get("database", "")
        obj_type = data.get("type", "table")
        conn_id = data.get("connection_id", "")

        if not name or not database or not conn_id:
            QMessageBox.warning(self.window(), t("common.error"), t("browser.missing_info"))
            return

        from PySide6.QtWidgets import QInputDialog

        target_db, ok = QInputDialog.getItem(
            self.window(),
            t("browser.copy_to_db"),
            t("browser.select_target_db", name=name),
            self._get_databases(conn_id),
            0,
            False,
        )
        if not ok or not target_db:
            return

        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if not connector:
            return

        try:
            if obj_type == "table":
                sql = f"CREATE TABLE `{target_db}`.`{name}` LIKE `{database}`.`{name}`"
                pool_loop.run_until_complete(connector.execute(sql))
                QMessageBox.information(
                    self.window(),
                    t("common.success"),
                    t("browser.table_copied", name=name, target=target_db),
                )
            elif obj_type == "view":
                sql = f"CREATE VIEW `{target_db}`.`{name}` AS SELECT * FROM `{database}`.`{name}`"
                pool_loop.run_until_complete(connector.execute(sql))
                QMessageBox.information(
                    self.window(),
                    t("common.success"),
                    t("browser.view_copied", name=name, target=target_db),
                )
            else:
                QMessageBox.information(
                    self.window(), t("common.notice"), t("browser.unsupported_copy", type=obj_type)
                )
        except Exception as e:
            QMessageBox.warning(self.window(), t("browser.copy_failed"), str(e))

    def _get_databases(self, conn_id: str) -> list[str]:
        from open_navicat.dal.connection_pool import _get_loop as _pool_loop_getter

        pool_loop = _pool_loop_getter()
        from open_navicat.dal.connection_pool import connection_pool

        connector = connection_pool.get(conn_id)
        if not connector:
            return []
        try:
            dbs = pool_loop.run_until_complete(connector.list_databases())
            return [d.name for d in dbs]
        except Exception as e:
            logger.warning("Failed to list databases: %s", e)
            return []

    def _show_properties(self, item: QTreeWidgetItem) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        from PySide6.QtWidgets import QMessageBox

        info_lines = [f"{k}: {v}" for k, v in data.items() if k != "info"]
        QMessageBox.information(self.window(), t("browser.properties"), "\n".join(info_lines))

    # ──────────────────────────────────────────────
    # View mode / sort / column / system / favorites
    # ──────────────────────────────────────────────

    _current_view_mode: str = "list"
    _groups_hidden: bool = False
    _show_system_objects: bool = False

    def set_view_mode(self, mode: str) -> None:
        """Switch between list / detail / ER diagram view modes."""
        self._current_view_mode = mode
        if mode == "detail":
            self._enrich_item_labels()
        else:
            self._restore_item_labels()

    def _enrich_item_labels(self) -> None:
        """Append type/badge info to every visible item's label."""
        from PySide6.QtWidgets import QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data:
                extra = data.get("type", "")
                if data.get("host"):
                    extra = f"{data.get('host')}:{data.get('port', '')}"
                base = data.get("name", item.text(0))
                item.setText(0, f"{base}  [{extra}]" if extra else base)
            it += 1

    def _restore_item_labels(self) -> None:
        """Restore original labels from UserRole data."""
        from PySide6.QtWidgets import QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data.get("name"):
                item.setText(0, data["name"])
            it += 1

    def set_groups_visible(self, visible: bool) -> None:
        """Show or hide group container items."""
        self._groups_hidden = not visible
        from PySide6.QtWidgets import QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data.get("type") == "group":
                item.setHidden(not visible)
            it += 1

    def show_sort_menu(self) -> None:
        """Show a popup menu to select sort criterion for the tree."""
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        for label, key in [("Name", "name"), ("Type", "type"), ("Host", "host")]:
            act = menu.addAction(label)
            act.triggered.connect(lambda checked, k=key: self._sort_tree(k))
        pos = (
            self.viewport().mapToGlobal(self.visualItemRect(self.currentItem()).topLeft())
            if self.currentItem()
            else self.mapToGlobal(self.rect().topLeft())
        )
        menu.exec(pos)

    def _sort_tree(self, key: str) -> None:
        """Sort top-level items by the given UserRole data key."""
        items = []
        for i in range(self.topLevelItemCount()):
            top_item = self.topLevelItem(i)
            if top_item is not None:
                items.append(top_item)
        items.sort(key=lambda it: (it.data(0, Qt.ItemDataRole.UserRole) or {}).get(key, "") or "")
        for idx, it in enumerate(items):
            parent = it.parent()
            if parent:
                parent.removeChild(it)
                parent.insertChild(idx, it)
            else:
                self.takeTopLevelItem(self.indexOfTopLevelItem(it))
                self.insertTopLevelItem(idx, it)

    def show_column_selector(self) -> None:
        """Show a dialog to select which columns appear in table-list view."""
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(
            self,
            "Select Columns",
            "Column visibility can be adjusted in the table list's header context menu.",
        )

    def set_system_objects_visible(self, visible: bool) -> None:
        """Toggle visibility of system databases."""
        self._show_system_objects = visible
        system_dbs = {
            "mysql",
            "sys",
            "information_schema",
            "performance_schema",
            "pg_catalog",
            "template0",
            "template1",
        }
        from PySide6.QtWidgets import QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data.get("type") == "database":
                name = data.get("name", "")
                if name.lower() in system_dbs:
                    item.setHidden(not visible)
            it += 1

    def _navigate_to_favorite(self, fav: dict) -> None:
        """Select and expand to a favorited object in the tree."""
        conn_id = fav.get("connection_id", "")
        obj_name = fav.get("name", "")
        from PySide6.QtWidgets import QMessageBox, QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data:
                cid = data.get("id", data.get("connection_id", ""))
                name = data.get("name", "")
                if cid == conn_id and name == obj_name:
                    self.setCurrentItem(item)
                    self.scrollToItem(item)
                    p = item.parent()
                    while p:
                        p.setExpanded(True)
                        p = p.parent()
                    return
            it += 1
        QMessageBox.information(
            self,
            "Not Found",
            f"Favorite '{obj_name}' not found in the object tree. Please connect first.",
        )
