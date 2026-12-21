"""CPACS structure and TiGL preview tab for RCAIDE-GUI."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree
import pyvista as pv
from pyvistaqt import QtInteractor
from PyQt6.QtCore import QEvent, QProcess, QProcessEnvironment, QSignalBlocker, Qt, QTimer
from PyQt6.QtGui import QKeySequence, QUndoCommand, QUndoStack
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHeaderView, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QSplitter, QStyle, QTableWidget, QTableWidgetItem, QToolBar,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
from vtkmodules.vtkRenderingCore import vtkCellPicker

from . import document


SP = QStyle.StandardPixmap
ROLE = Qt.ItemDataRole.UserRole
COLORS = {"wing": "#99c6d0", "fuselage": "#b7c2cd", "engine": "#dab586"}


def runtime_root():
    bundled = document.PORTABLE_ROOT / "runtime" / "tigl"
    fallback = bundled if bundled.is_dir() else r"D:\CPACS-Exchange\.runtime\tigl350"
    return Path(os.environ.get("MA25_TIGL_ROOT", fallback))


def runtime_environment(root):
    env = QProcessEnvironment.systemEnvironment()
    for key in ("QT_API", "QT_QPA_PLATFORM", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH",
                "PYTHONPATH", "PYTHONHOME"):
        env.remove(key)
    env.insert("PATH", ";".join(map(str, (root, root / "Library/bin", root / "Scripts",
                                         env.value("PATH")))))
    return env


class EditValue(QUndoCommand):
    def __init__(self, node, attribute, value):
        super().__init__(f"Edit {attribute or node.tag}")
        self.node, self.attribute, self.value = node, attribute, value
        self.previous = node.get(attribute) if attribute is not None else node.text

    def apply(self, value):
        if self.attribute is None:
            self.node.text = value
        else:
            self.node.set(self.attribute, value)

    def redo(self):
        self.apply(self.value)

    def undo(self):
        self.apply(self.previous)


class CpacsPage(QWidget):
    def __init__(self, parent=None, *, off_screen=False):
        super().__init__(parent)
        self.doc = self.path = self.scene_key = None
        self.revision = 0
        self.items = {}
        self.uid_nodes = {}
        self.actors = {}
        self.actor_uids = {}
        self.actor_kinds = {}
        self.highlighted_uid = None
        self.press_position = self.pending_pick = None
        self.picker = vtkCellPicker()
        self.picker.PickFromListOn()
        self.pick_timer = QTimer(self, singleShot=True)
        self.pick_timer.timeout.connect(self.pick_at_position)
        self.failures = {}
        self.job_dir = None
        self.viewer_dirs = {}
        self.history = QUndoStack(self)
        self.history.indexChanged.connect(self.document_changed)
        self.history.cleanChanged.connect(self.update_title)
        self.refresh_timer = QTimer(self, singleShot=True, interval=350)
        self.refresh_timer.timeout.connect(self.start_preview)
        self.deadline = QTimer(self, singleShot=True, interval=60000)
        self.deadline.timeout.connect(self.timeout)
        self.process = QProcess(self)
        self.process.finished.connect(self.preview_finished)
        self.process.errorOccurred.connect(self.process_error)

        layout = QVBoxLayout(self)
        toolbar = QToolBar()
        layout.addWidget(toolbar)
        self.add_action(toolbar, SP.SP_DialogOpenButton, "Open CPACS XML", self.open_dialog,
                        "Ctrl+Alt+O")
        self.save_action = self.add_action(toolbar, SP.SP_DialogSaveButton, "Save As",
                                           self.save_dialog, "Ctrl+Shift+S")
        for icon, action, shortcut in (
            (SP.SP_ArrowBack, self.history.createUndoAction(self), QKeySequence.StandardKey.Undo),
            (SP.SP_ArrowForward, self.history.createRedoAction(self), QKeySequence.StandardKey.Redo),
        ):
            action.setIcon(self.style().standardIcon(icon))
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
            toolbar.addAction(action)
        toolbar.addSeparator()
        self.model = QComboBox()
        self.model.setToolTip("Aircraft model uID")
        self.model.currentIndexChanged.connect(self.model_changed)
        toolbar.addWidget(self.model)
        self.view = QComboBox()
        self.view.addItems(["Aircraft components", "Full XML"])
        self.view.currentIndexChanged.connect(self.rebuild_tree)
        toolbar.addWidget(self.view)
        toolbar.addSeparator()
        self.viewer_action = self.add_action(toolbar, SP.SP_FileDialogContentsView,
                                             "Open in TiGLCreator", self.open_creator)
        self.fit_action = self.add_action(toolbar, SP.SP_BrowserReload, "Fit geometry", self.fit)

        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        splitter = QSplitter()
        layout.addWidget(splitter, stretch=1)
        left = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(left)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["CPACS node", "uID / value"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(self.select_tree)
        left.addWidget(self.tree)

        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.properties = QTableWidget(0, 2)
        self.properties.setHorizontalHeaderLabels(["Field", "Value"])
        self.properties.horizontalHeader().setStretchLastSection(True)
        self.properties.verticalHeader().hide()
        self.properties.itemChanged.connect(self.edit_property)
        detail_layout.addWidget(self.properties)
        detail_bar = QToolBar()
        self.reference_action = self.add_action(
            detail_bar, SP.SP_ArrowRight, "Go to referenced uID", self.follow_reference)
        self.visibility_action = self.add_action(
            detail_bar, SP.SP_DialogYesButton, "Show selected component", self.toggle_visibility)
        self.visibility_action.setCheckable(True)
        detail_layout.addWidget(detail_bar)
        left.addWidget(details)
        left.setSizes([430, 190])

        self.plot = QtInteractor(parent=splitter, off_screen=off_screen, auto_update=False)
        splitter.addWidget(self.plot.interactor)
        self.plot.set_background("#20262c")
        self.plot.add_axes()
        if self.plot.iren is not None:
            self.plot.installEventFilter(self)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 760])

        self.issues = QListWidget()
        self.issues.setMaximumHeight(76)
        self.issues.itemActivated.connect(self.go_to_issue)
        self.issues.hide()
        layout.addWidget(self.issues)
        self.status = QLabel("Open a CPACS XML file")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.update_title()
        self.select_tree(None)
        self.fit_action.setEnabled(False)

    def add_action(self, toolbar, icon, text, callback, shortcut=None):
        action = toolbar.addAction(self.style().standardIcon(icon), text, callback)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
        return action

    def accept_discard(self):
        return self.history.isClean() or QMessageBox.question(
            self, "CPACS XML", "Discard unsaved CPACS edits?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Discard

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open CPACS XML",
                                               str(self.path or document.BASELINE), "XML (*.xml)")
        if path and self.accept_discard():
            self.open_path(Path(path))

    def open_path(self, path):
        try:
            tree = document.parse(path)
        except (OSError, ValueError, etree.LxmlError) as error:
            QMessageBox.warning(self, "Open CPACS XML", str(error))
            return False
        self.path, self.doc = path.resolve(), tree
        with QSignalBlocker(self.history):
            self.history.clear()
        self.clear_scene()
        self.scene_key = None
        with QSignalBlocker(self.model):
            self.model.clear()
            for node in tree.getroot().findall("./vehicles/aircraft/model"):
                uid = node.get("uID", "")
                self.model.addItem(uid or "(missing uID)", node)
        self.document_changed()
        return True

    def update_title(self):
        name = self.path.name if self.path else ""
        self.title.setText(name + ("" if self.history.isClean() else " *"))
        self.title.setToolTip(str(self.path) if self.path else "")
        self.save_action.setEnabled(self.doc is not None)
        self.viewer_action.setEnabled(self.doc is not None)

    def model_changed(self):
        self.document_changed()

    def document_changed(self):
        self.revision += 1
        self.uid_nodes.clear()
        for node in self.doc.getroot().iter(etree.Element):
            uid = node.get("uID")
            if uid is not None:
                self.uid_nodes.setdefault(uid, node)
        for index in range(self.model.count()):
            node = self.model.itemData(index)
            self.model.setItemText(index, node.get("uID") or "(missing uID)")
        self.rebuild_tree()
        self.update_title()
        self.refresh_timer.start()
        if self.scene_key:
            self.status.setText("Preview updating; displaying previous geometry")

    def rebuild_tree(self):
        selected = self.current_node()
        expanded = {node for node, item in self.items.items() if item.isExpanded()}
        self.items.clear()
        with QSignalBlocker(self.tree):
            self.tree.clear()
            if self.doc is not None:
                root = self.doc.getroot() if self.view.currentIndex() == 1 else self.model.currentData()
                if root is not None:
                    root_item = self.add_node(root, self.tree, expanded)
                    root_item.setExpanded(True)
                    if self.view.currentIndex() == 0 and not expanded:
                        for i in range(root_item.childCount()):
                            if root_item.child(i).text(0) in ("fuselages", "wings", "engines"):
                                root_item.child(i).setExpanded(True)
                if selected in self.items:
                    self.tree.setCurrentItem(self.items[selected])
        self.select_tree(self.tree.currentItem())

    def add_node(self, node, parent, expanded):
        text = node.get("uID") or (node.text or "").strip()
        item = QTreeWidgetItem(parent, [str(node.tag), text[:100]])
        item.setData(0, ROLE, node)
        self.items[node] = item
        if node.get("uID") in self.failures:
            item.setToolTip(0, self.failures[node.get("uID")])
        for child in node.iterchildren(etree.Element):
            self.add_node(child, item, expanded)
        item.setExpanded(node in expanded)
        return item

    def current_node(self):
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item else None

    def selected_uid(self):
        if self.scene_key and self.scene_key[1] is not self.model.currentData():
            return None
        node = self.current_node()
        while node is not None:
            uid = node.get("uID")
            if uid in self.actors:
                return uid
            if uid in self.failures:
                return None
            node = node.getparent()
        return None

    def select_tree(self, item, _previous=None):
        node = item.data(0, ROLE) if item else None
        with QSignalBlocker(self.properties):
            self.properties.setRowCount(0)
            if node is not None:
                for attribute, value in node.attrib.items():
                    self.add_property(f"@{attribute}", attribute, value)
                if len(node) == 0:
                    self.add_property("Text", None, node.text or "")
        self.reference_action.setEnabled(self.reference_node() is not None)
        self.highlight()

    def add_property(self, name, attribute, value):
        row = self.properties.rowCount()
        self.properties.insertRow(row)
        key = QTableWidgetItem(name)
        key.setFlags(key.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.properties.setItem(row, 0, key)
        item = QTableWidgetItem(value)
        item.setData(ROLE, attribute)
        self.properties.setItem(row, 1, item)

    def edit_property(self, item):
        node = self.current_node()
        if node is None or item.column() != 1:
            return
        attribute = item.data(ROLE)
        old_value = node.get(attribute) if attribute is not None else node.text
        if (old_value or "") != item.text():
            self.history.push(EditValue(node, attribute, item.text()))

    def reference_node(self):
        node = self.current_node()
        if node is None or not node.tag.endswith("UID") or not node.text:
            return None
        return self.uid_nodes.get(node.text.strip())

    def follow_reference(self):
        self.focus_node(self.reference_node())

    def focus_node(self, node):
        if node is None:
            return
        if node not in self.items:
            self.view.setCurrentIndex(1)
        item = self.items.get(node)
        if item:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)

    def go_to_issue(self, item):
        self.focus_node(item.data(ROLE))

    def show_issues(self, issues):
        self.issues.clear()
        for node, message in issues:
            item = QListWidgetItem(message)
            item.setToolTip(message)
            item.setData(ROLE, node)
            self.issues.addItem(item)
        self.issues.setVisible(bool(issues))

    def checked_document(self):
        try:
            errors = document.validation_errors(self.doc)
        except (OSError, ValueError, etree.LxmlError) as error:
            errors = [(None, str(error))]
        self.show_issues(errors)
        return not errors

    def save_dialog(self):
        if self.doc is None or not self.checked_document():
            return
        name, _ = QFileDialog.getSaveFileName(self, "Save CPACS XML As", str(self.path), "XML (*.xml)")
        if name:
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(".xml")
            try:
                document.write_atomic(self.doc, path)
            except OSError as error:
                QMessageBox.warning(self, "Save CPACS XML", str(error))
                return
            self.path = path.resolve()
            self.history.setClean()
            self.update_title()

    def preview_eligible(self):
        if self.doc is None:
            return False
        if not self.checked_document():
            self.preview_unavailable("XML validation failed")
            return False
        external = self.doc.xpath("//*[local-name()='externaldata' or local-name()='linkToFile']")
        if external:
            self.show_issues([(external[0], "External CPACS geometry/data is unavailable in preview.")])
            self.preview_unavailable("External references cannot be previewed")
            return False
        return True

    def preview_unavailable(self, message):
        suffix = " | Previous geometry" if self.scene_key else " | No geometry"
        self.status.setText(message + suffix)

    def start_preview(self):
        if self.process.state() != QProcess.ProcessState.NotRunning:
            return
        if not self.preview_eligible():
            return
        node = self.model.currentData()
        if node is None:
            self.status.setText("No aircraft model in this document")
            return
        root = runtime_root()
        python = root / "python.exe"
        if not python.is_file():
            self.status.setText("TiGL Python not found; set MA25_TIGL_ROOT")
            return
        self.job_dir = TemporaryDirectory(prefix="ma25-cpacs-")
        output = Path(self.job_dir.name)
        snapshot = output / "preview.xml"
        try:
            document.write(self.doc, snapshot)
        except (OSError, etree.LxmlError) as error:
            self.cleanup_job()
            self.status.setText(f"Could not write preview snapshot: {error}")
            return
        self.job_revision = self.revision
        self.job_model = node
        self.timed_out = False
        self.process.setProcessEnvironment(runtime_environment(root))
        self.process.setWorkingDirectory(str(root))
        self.status.setText("TiGL rebuilding geometry..." if not self.scene_key else
                            "TiGL rebuilding; displaying previous geometry")
        self.process.start(str(python), ["-E", "-s", "-B",
                           str(Path(__file__).with_name("tigl_worker.py")),
                           str(snapshot), node.get("uID"), str(output)])
        self.deadline.start()

    def timeout(self):
        self.timed_out = True
        self.process.kill()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.status.setText(f"TiGL could not start: {self.process.errorString()}")
            self.cleanup_job()

    def cleanup_job(self):
        self.deadline.stop()
        if self.job_dir:
            self.job_dir.cleanup()
            self.job_dir = None

    def preview_finished(self, code, exit_status):
        stdout = bytes(self.process.readAllStandardOutput()).decode(errors="replace")
        stderr = bytes(self.process.readAllStandardError()).decode(errors="replace")
        try:
            if self.job_revision != self.revision or not self.job_dir:
                return
            if self.timed_out:
                raise RuntimeError("TiGL preview timed out.")
            if code != 0 or exit_status != QProcess.ExitStatus.NormalExit:
                lines = (stderr or stdout).strip().splitlines()
                raise RuntimeError(lines[-1] if lines else f"TiGL exited with code {code}.")
            output = Path(self.job_dir.name)
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            meshes = {}
            for entry in result["components"]:
                if "mesh" in entry:
                    mesh = pv.read(output / entry["mesh"])
                    if mesh.n_cells:
                        meshes[entry["uid"]] = (mesh, entry["kind"])
            if not meshes:
                raise RuntimeError("TiGL returned no displayable geometry.")
            issues = self.install_scene(meshes, result)
            self.show_issues(issues)
            self.status.setText(f"TiGL {result['version']} | {len(meshes)} components"
                                + (f" | {len(issues)} geometry notices" if issues else ""))
        except (OSError, ValueError, RuntimeError) as error:
            self.show_issues([(None, str(error))])
            self.preview_unavailable("TiGL preview failed")
        finally:
            self.cleanup_job()
            if self.job_revision != self.revision and not self.refresh_timer.isActive():
                self.refresh_timer.start()

    def install_scene(self, meshes, result):
        preserve = self.scene_key == (self.doc, self.job_model)
        camera = self.plot.camera_position if preserve else None
        hidden = {uid for uid, actor in self.actors.items() if not actor.visibility} if preserve else set()
        self.clear_scene()
        for uid, (mesh, kind) in meshes.items():
            actor = self.plot.add_mesh(mesh, color=COLORS[kind], name=uid,
                                       reset_camera=False, render=False)
            actor.visibility = uid not in hidden
            self.actors[uid] = actor
            self.actor_uids[actor.GetAddressAsString("")] = uid
            self.actor_kinds[uid] = kind
            locator = vtkStaticCellLocator()
            locator.SetDataSet(actor.mapper.dataset)
            locator.BuildLocator()
            self.picker.AddLocator(locator)
            self.picker.AddPickList(actor)
        self.scene_key = (self.doc, self.job_model)
        if camera is not None:
            self.plot.camera_position = camera
            self.plot.reset_camera_clipping_range()
        else:
            self.fit()
        self.fit_action.setEnabled(True)
        issues = []
        for entry in result["components"]:
            uid = entry["uid"]
            if uid not in meshes:
                self.failures[uid] = f"{uid}: {entry.get('error', 'Empty mesh')}"
        for node in self.job_model.iter(etree.Element):
            if node.tag == "cargoContainer":
                uid = node.get("uID")
                self.failures[uid] = f"{uid}: XML only in this preview"
            if node.get("uID") in self.failures:
                issues.append((node, self.failures[node.get("uID")]))
        self.rebuild_tree()
        self.plot.update()
        return issues

    def clear_scene(self):
        self.cancel_pick()
        self.picker.InitializePickList()
        self.picker.RemoveAllLocators()
        for actor in self.actors.values():
            self.plot.remove_actor(actor, reset_camera=False, render=False)
        self.actors.clear()
        self.actor_uids.clear()
        self.actor_kinds.clear()
        self.highlighted_uid = None
        self.failures.clear()
        self.fit_action.setEnabled(False)
        self.plot.update()

    def fit(self):
        if self.actors:
            self.plot.view_isometric(render=False)
            self.plot.update()

    def highlight(self):
        uid = self.selected_uid()
        previous = self.highlighted_uid
        if previous != uid:
            if previous in self.actors:
                self.actors[previous].prop.color = COLORS[self.actor_kinds[previous]]
            if uid is not None:
                self.actors[uid].prop.color = "#ffd166"
            self.highlighted_uid = uid
            self.plot.update()
        with QSignalBlocker(self.visibility_action):
            self.visibility_action.setEnabled(uid is not None)
            self.visibility_action.setChecked(bool(uid and self.actors[uid].visibility))

    def toggle_visibility(self, visible):
        uid = self.selected_uid()
        if uid is not None:
            self.actors[uid].visibility = visible
            self.plot.update()

    def eventFilter(self, watched, event):
        if watched is self.plot:
            kind = event.type()
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self.press_position = event.position().toPoint()
            elif kind == QEvent.Type.MouseMove and self.press_position is not None:
                if self.dragged(event.position().toPoint()):
                    self.press_position = None
            elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                position = event.position().toPoint()
                if self.press_position is not None and not self.dragged(position):
                    self.pending_pick = position
                    # Leave VTK's input handler before updating the tree and scheduling a repaint.
                    self.pick_timer.start(0)
                self.press_position = None
            elif kind in (QEvent.Type.Hide, QEvent.Type.UngrabMouse):
                self.press_position = None
        return super().eventFilter(watched, event)

    def dragged(self, position):
        return (position - self.press_position).manhattanLength() >= QApplication.startDragDistance()

    def cancel_pick(self):
        self.pick_timer.stop()
        self.press_position = self.pending_pick = None

    def pick_at_position(self):
        position, self.pending_pick = self.pending_pick, None
        if (position is None or not self.plot.isVisible() or not self.scene_key
                or self.scene_key[1] is not self.model.currentData()):
            return
        scale = self.plot.devicePixelRatioF()
        x = round(position.x() * scale)
        y = round((self.plot.height() - position.y() - 1) * scale)
        if self.picker.Pick(x, y, 0, self.plot.renderer):
            self.pick(self.picker.GetActor())

    def pick(self, actor):
        if actor is not None and self.scene_key and self.scene_key[1] is self.model.currentData():
            uid = self.actor_uids.get(actor.GetAddressAsString(""))
            self.focus_node(self.uid_nodes.get(uid))

    def open_creator(self):
        if not self.preview_eligible():
            return
        root = runtime_root()
        program = root / "Library/bin/tiglcreator.exe"
        if not program.is_file():
            QMessageBox.warning(self, "TiGLCreator", f"Executable unavailable:\n{program}")
            return
        scratch = None
        path = self.path
        if not self.history.isClean():
            scratch = TemporaryDirectory(prefix="ma25-creator-")
            path = Path(scratch.name) / self.path.name
            try:
                document.write(self.doc, path)
            except (OSError, etree.LxmlError) as error:
                scratch.cleanup()
                QMessageBox.warning(self, "TiGLCreator", str(error))
                return
        process = QProcess(self)
        self.viewer_dirs[process] = scratch
        process.setProcessEnvironment(runtime_environment(root))
        process.setWorkingDirectory(str(program.parent))
        process.finished.connect(lambda: self.creator_closed(process))
        process.errorOccurred.connect(lambda error: self.creator_failed(process, error))
        process.start(str(program), [str(path)])

    def creator_failed(self, process, error):
        if error == QProcess.ProcessError.FailedToStart:
            QMessageBox.warning(self, "TiGLCreator", process.errorString())
            self.creator_closed(process)

    def creator_closed(self, process):
        scratch = self.viewer_dirs.pop(process, None)
        if scratch:
            scratch.cleanup()
        process.deleteLater()

    def shutdown_vtk(self):
        self.cancel_pick()
        self.plot.removeEventFilter(self)
        self.picker.InitializePickList()
        self.picker.RemoveAllLocators()
        self.refresh_timer.stop()
        self.process.blockSignals(True)
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
        self.cleanup_job()
        for process in list(self.viewer_dirs):
            process.blockSignals(True)
            process.kill()
            process.waitForFinished(1000)
            self.creator_closed(process)
        self.plot.close()
