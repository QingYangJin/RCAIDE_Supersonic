"""Launch the existing RCAIDE-GUI main window with the CPACS tab."""

import argparse
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_API", "pyqt6")

from main import App
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QApplication
from qt_material import apply_stylesheet
from utilities import APP_DATA

from cpacs_viewer.page import CpacsPage


class RcaideWithCpacs(App):
    def __init__(self, *, off_screen=False):
        self.cpacs_page = None
        super().__init__()
        self.cpacs_page = CpacsPage(self, off_screen=off_screen)
        geometry = next(i for i in range(self.tabs.count())
                        if self.tabs.tabText(i) == "Visualize Geometry")
        self.tabs.insertTab(geometry + 1, self.cpacs_page, "CPACS XML")
        file_menu = self.menuBar().actions()[0].menu()
        quit_action = next(action for action in file_menu.actions() if action.text() == "Quit")
        quit_action.triggered.disconnect()
        quit_action.triggered.connect(self.close)
        action = QAction("Open CPACS XML...", self)
        action.triggered.connect(self.open_cpacs_dialog)
        file_menu.insertAction(file_menu.actions()[0], action)

    def open_cpacs_dialog(self):
        self.tabs.setCurrentWidget(self.cpacs_page)
        self.cpacs_page.open_dialog()

    def on_tab_change(self, index):
        if index >= 0 and self.tabs.widget(index) is not self.cpacs_page:
            super().on_tab_change(index)

    def shutdown_vtk(self):
        if not self._vtk_shutdown and self.cpacs_page is not None:
            self.cpacs_page.shutdown_vtk()
        super().shutdown_vtk()

    def closeEvent(self, event):
        if self.cpacs_page is not None and not self.cpacs_page.accept_discard():
            event.ignore()
            return
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", nargs="?", type=Path)
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setWindowIcon(QIcon(os.path.join(APP_DATA, "images", "logo.png")))
    window = RcaideWithCpacs()
    apply_stylesheet(app, theme=os.path.join(APP_DATA, "style_sheets", "rcaide_dark_theme.xml"),
                     extra={"density_scale": "-2", "font_size": "15px", "menubar": "#021a32"})
    window.show()
    if args.xml:
        window.tabs.setCurrentWidget(window.cpacs_page)
        window.cpacs_page.open_path(args.xml)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
