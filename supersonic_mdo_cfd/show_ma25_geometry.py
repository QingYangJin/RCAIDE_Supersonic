"""Open the current Ma25 in RCAIDE-GUI's interactive geometry widget."""

import argparse
from itertools import cycle
import json
import os
from pathlib import Path
import sys
import traceback

os.environ.setdefault('QT_API', 'pyqt6')

import numpy as np
import pyvista as pv
from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QLineEdit, QMessageBox, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)
from tabs.visualize_geometry.visualize_geometry import (
    CustomInteractorStyle, VisualizeGeometryWidget, generate_3d_fuselage_points,
    generate_3d_wing_points, generate_vtk_object,
)
from RCAIDE.Library.Plots.Geometry.generate_3d_torus_points import generate_3d_torus_points

from ma25_layout import (
    CONTINUOUS_LAYOUT, CONTINUOUS_OUTPUT, DEFAULT_OUTPUT, LAYOUT, NATIVE_FILE,
    WING_PRIMARY_LAYOUT, WING_PRIMARY_OUTPUT, aisle_bounds, build_packaged_vehicle,
    export_native, tank_collection, tank_specs, tank_surfaces, wheel_centers,
)


WINGS = {
    'main_wing': ('主翼', '#407b9f'),
    'v_tail': ('V 尾', '#16867b'),
    'ventral_fin_left': ('左腹鳍', '#a34a69'),
    'ventral_fin_right': ('右腹鳍', '#a34a69'),
}
GEARS = {
    'nose_gear': '前起落架',
    'main_gear_inner_left': '左内主起落架',
    'main_gear_inner_right': '右内主起落架',
    'main_gear_outer_left': '左外主起落架',
    'main_gear_outer_right': '右外主起落架',
}
TANK_COLORS = ('#b45b19', '#d49325', '#c34431', '#d68825')
TANK_LABELS = {'trim': '前机身调节箱', 'root_front': '翼根前舱',
               'root_rear': '翼根后舱', 'middle_outer': '中外翼舱',
               'annular_trim': '环形调节箱', 'continuous_wing': '左右连续翼箱'}


class Ma25Geometry(VisualizeGeometryWidget):
    def __init__(self, vehicle, layout_path=LAYOUT, output=DEFAULT_OUTPUT):
        self.vehicle = vehicle
        self.layout_path = layout_path
        self.output = output
        super().__init__(show_lopa=False, show_fuel_tanks=False, show_cargo_bays=False,
                         start_interactor=False)
        self.update_toolbar()
        self.toolbar.addAction('编辑油箱和起落架', self.edit_layout)
        if 'annular_trim' in tank_collection(vehicle):
            self.toolbar.addAction('通道视图', self.aisle_view)
        for button, label in ((self.pan_button, '平移'), (self.zoom_in_button, '放大'),
                              (self.zoom_out_button, '缩小'), (self.front_button, '前视'),
                              (self.side_button, '侧视'), (self.top_button, '俯视'),
                              (self.isometric_button, '等轴视图')):
            button.setText(label)

    def colorbar(self):
        panel = QWidget(self)
        panel.setFixedWidth(204)
        self.part_list = QVBoxLayout(panel)
        self.part_list.setContentsMargins(6, 8, 10, 4)
        self.part_list.setSpacing(4)
        return panel

    def add_part(self, label, color, actors):
        control = QCheckBox(label)
        control.setChecked(True)
        control.setStyleSheet(f'QCheckBox {{ color: {color}; }}')
        self.part_list.addWidget(control)

        def show_part(visible):
            for actor in actors:
                actor.SetVisibility(visible)
            self.plotter.render()

        control.toggled.connect(show_part)

    def add_surface(self, points, color, opacity=1.):
        return self.plotter.add_mesh(generate_vtk_object(points), color=color, opacity=opacity,
                                     smooth_shading=True, show_scalar_bar=False)

    def run_solve(self):
        self.plotter.clear()
        while self.part_list.count():
            item = self.part_list.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.renderer = self.plotter.renderer
        self.render_window_interactor = self.vtkWidget.GetRenderWindow().GetInteractor()
        self.get_camera = self.renderer.GetActiveCamera()
        self.render_window_interactor.SetInteractorStyle(CustomInteractorStyle())
        self.render_window_interactor.Initialize()
        self.plotter.set_background('#f4f7fa')
        self.plotter.add_axes()
        self.plotter.enable_parallel_projection()

        vehicle = self.vehicle
        self.part_list.addWidget(QLabel('外形和货舱'))
        for body in vehicle.fuselages:
            color = '#6b7f91'
            points = generate_3d_fuselage_points(body, 96).PTS
            self.add_part('机身', color, [self.add_surface(points, color, .24)])
        for wing in vehicle.wings:
            label, color = WINGS[wing.tag]
            points = generate_3d_wing_points(wing, 101).PTS
            opacity = .25 if wing.tag == 'main_wing' else .9
            actors = [self.add_surface(points, color, opacity)]
            if wing.xz_plane_symmetric:
                actors.append(self.add_surface(points * [1, -1, 1], color, opacity))
            self.add_part(label, color, actors)

        for bay in vehicle.cargo_bays:
            lower = np.asarray(bay.origin[0])
            upper = lower + [bay.length, bay.width, bay.height]
            box = pv.Box(bounds=tuple(np.column_stack((lower, upper)).ravel()))
            color = '#7446a3'
            actors = [self.plotter.add_mesh(box, color=color, opacity=.20),
                      self.plotter.add_mesh(box.extract_feature_edges(), color=color, line_width=2.5)]
            self.add_part('货舱包络', color, actors)

        self.part_list.addWidget(QLabel('油箱 · 初步容量'))
        for tank, color in zip(tank_collection(vehicle), cycle(TANK_COLORS)):
            label = f'{TANK_LABELS.get(tank.tag, tank.tag.upper())}   {tank.capacity_kg / 1000:.1f} t'
            actors = [self.add_surface(points, color, .96) for points in tank_surfaces(vehicle, tank)]
            self.add_part(label, color, actors)
            if tank.get('ma25_annulus'):
                aisle = pv.Box(bounds=aisle_bounds(vehicle.fuselages[tank.fuselage_tag], tank))
                color = '#087e8b'
                self.add_part('中部通行净空', color, [self.plotter.add_mesh(
                    aisle.extract_feature_edges(), color=color, line_width=3)])

        self.part_list.addWidget(QLabel('放下的起落架'))
        for gear in vehicle.landing_gears:
            color = '#2b4057'
            centers = wheel_centers(gear)
            actors = []
            for point in centers:
                tire = generate_3d_torus_points(point, gear.tire_diameter, gear.rim_diameter,
                                               gear.tire_width, tessellation=64)
                actors.append(self.add_surface(tire, color))
            mount = np.array(gear.origin[0])
            axle = centers.mean(axis=0)
            support = pv.Line(mount, axle).tube(radius=.075)
            actors.append(self.plotter.add_mesh(support, color='#64748b'))
            if len(centers) > 2:
                beam = pv.Line((centers[:, 0].min(), axle[1], axle[2]),
                               (centers[:, 0].max(), axle[1], axle[2])).tube(radius=.07)
                actors.append(self.plotter.add_mesh(beam, color='#64748b'))
            for row in centers.reshape(-1, 2, 3):
                actors.append(self.plotter.add_mesh(pv.Line(*row).tube(radius=.06), color='#64748b'))
            self.add_part(f'{GEARS[gear.tag]}（{len(centers)} 轮）', color, actors)
        self.part_list.addStretch(1)
        self.isometric_function()

    def isometric_function(self):
        self.plotter.camera_position = [(8., -108., 86.), (47., 0., -.5), (0., 0., 1.)]
        self.plotter.reset_camera()
        self.plotter.camera.zoom(1.15)
        self.plotter.render()

    def aisle_view(self):
        tank = tank_collection(self.vehicle).annular_trim
        front, rear, *_ = aisle_bounds(self.vehicle.fuselages[tank.fuselage_tag], tank)
        self.plotter.camera_position = [(front - 8., 0., 0.), (front + 2., 0., 0.), (0., 0., 1.)]
        self.plotter.camera.parallel_scale = 4.2
        self.plotter.camera.clipping_range = (7.5, rear - front + 8.5)
        self.plotter.render()

    def edit_layout(self):
        editor = LayoutEditor(self)
        if editor.exec():
            self.vehicle = editor.vehicle
            self.run_solve()


class LayoutEditor(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Ma25 油箱和起落架')
        self.resize(650, 680)
        self.config = json.loads(parent.layout_path.read_text(encoding='utf-8'))
        self.entries = []
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        fuel = self.config['fuel']
        form = self.new_tab(tabs, '油箱')
        self.field(form, fuel, 'fill_fraction', '可装比例')
        for name, row in tank_specs(fuel).items():
            form.addRow(QLabel(TANK_LABELS.get(name, name.upper())))
            self.field(form, row, 'host', '部件标签')
            self.field(form, row, 'segments', '起止截面标签')
            if 'front' in row:
                self.field(form, row, 'front', '各截面前缘弦长比例')
                self.field(form, row, 'rear', '各截面后缘弦长比例')
            if 'annulus' in row:
                for key, label in (('outer_inset_m', '油箱外缘与蒙皮间隙'),
                                   ('radial_depth_m', '环形油腔径向深度'),
                                   ('aisle_width_m', '通行净宽'), ('aisle_height_m', '通行净高')):
                    self.field(form, row['annulus'], key, f'{label} (m)')
            if 'reference_fuel_t' in self.config:
                self.field(form, self.config['reference_fuel_t'], name, '参考油量 (t)')
        form = self.new_tab(tabs, '机身截面')
        frames = fuel['fuselage_frames_m']
        for tag in frames:
            self.field(form, frames, tag, f'{tag} (m)')
        if 'wing_ribs_y_m' in fuel:
            form = self.new_tab(tabs, '翼箱肋站')
            for tag in fuel['wing_ribs_y_m']:
                self.field(form, fuel['wing_ribs_y_m'], tag, f'{tag} Y (m)')
        form = self.new_tab(tabs, '起落架')
        gear = self.config['gear']
        for key, label in (
            ('ground_z', '地面 Z'), ('nose_x', '前轮轴 X'), ('main_x', '主轮组中心轴 X'),
            ('inner_y', '内侧主架半轮距'), ('outer_y', '外侧主架半轮距'),
            ('axle_pitch', '相邻主轮轴中心距'), ('tire_pitch', '同轴双轮中心距'),
        ):
            self.field(form, gear, key, f'{label} (m)')
        for key, label in (('nose_tire', '前轮'), ('main_tire', '主轮')):
            for dim, dim_label in (('diameter', '外径'), ('rim', '轮辋直径'), ('width', '轮胎宽度')):
                self.field(form, gear[key], dim, f'{label}{dim_label} (m)')
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存并重建')
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    @staticmethod
    def new_tab(tabs, title):
        panel = QWidget()
        form = QFormLayout(panel)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        tabs.addTab(scroll, title)
        return form

    def field(self, form, mapping, key, label):
        value = mapping[key]
        entry = QLineEdit(value if isinstance(value, str) else json.dumps(value))
        self.entries.append((mapping, key, entry, label))
        form.addRow(label, entry)

    def save(self):
        for row, key, entry, label in self.entries:
            try:
                row[key] = entry.text().strip() if key == 'host' else json.loads(entry.text())
            except ValueError:
                self.status.setText(f'{label} 的格式无法读取。')
                entry.setFocus()
                return
        try:
            parent = self.parentWidget()
            vehicle = build_packaged_vehicle(self.config, output=parent.output)
            temporary = parent.layout_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(self.config, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            export_native(vehicle, parent.output / NATIVE_FILE)
            temporary.replace(parent.layout_path)
        except (ValueError, TypeError, KeyError, OSError) as error:
            self.status.setText(str(error))
            return
        self.vehicle = vehicle
        self.accept()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot-only', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--wing-primary', action='store_true', help='Show the spanwise wing-tank layout.')
    mode.add_argument('--continuous', action='store_true', help='Show the continuous wing and annular trim tanks.')
    args = parser.parse_args()
    if args.continuous:
        layout_path, output, title = CONTINUOUS_LAYOUT, CONTINUOUS_OUTPUT, '连续翼箱与环形调节箱'
    elif args.wing_primary:
        layout_path, output, title = WING_PRIMARY_LAYOUT, WING_PRIMARY_OUTPUT, '机翼主储油方案'
    else:
        layout_path, output, title = LAYOUT, DEFAULT_OUTPUT, '油箱与起落架'
    app = QApplication(sys.argv[:1])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    app.setWindowIcon(QIcon(str(Path(__file__).with_name('cpacs_viewer') / 'rcaide.ico')))
    try:
        config = json.loads(layout_path.read_text(encoding='utf-8'))
        vehicle = build_packaged_vehicle(config, output=output)
        export_native(vehicle, output / NATIVE_FILE)
        window = Ma25Geometry(vehicle, layout_path, output)
        window.setWindowTitle(f'Ma25 | RCAIDE-GUI {title}')
        available = app.primaryScreen().availableGeometry()
        window.resize(min(1410, available.width()), min(870, available.height() - 44))
        window.show()
        window.raise_()
        window.activateWindow()
        window.run_solve()
    except Exception:
        detail = traceback.format_exc()
        if args.snapshot_only:
            raise
        QMessageBox.critical(None, 'Ma25 几何加载失败', detail)
        return 1

    if args.snapshot_only:
        def save_snapshot():
            path = output / 'ma25_rcaide_layout_gui.png'
            saved = window.grab().save(str(path))
            if args.continuous:
                window.aisle_view()
                saved &= window.grab().save(str(output / 'ma25_annular_aisle_gui.png'))
            window.close()
            app.exit(0 if saved else 1)

        QTimer.singleShot(500, save_snapshot)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
