import html
import json
# -*- coding: utf-8 -*-
"""
===============================================================================
TOPOLOGY CHECKER & FIXER FOR QGIS - VERSION 2.28 (SENIOR GIS ENGINE - DUPLICATE CONTROL & ATTRIBUTE PRESERVATION)
- AUDITORIA COMPLETA DE POLÍGONOS (OGC / GEOS):
  1. Overlaps
  2. Gaps
  3. Invalid Geometries (OGC / Self-intersections)
  4. 100% Coincident Duplicate Features
  5. Multi-Part Features (MultiPolygon)
  6. Redundant / Collinear Vertices & Slivers
- INDIVIDUAL ACTIONS & BATCH FIXES
- 100% PRESERVATION OF GEOMETRIC DATA & ATTRIBUTES
===============================================================================
"""

import os
import math
from datetime import datetime
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QToolButton,
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QAbstractItemView,
    QTableWidget, QTableWidgetItem, QHeaderView, QMenu,
    QLabel, QComboBox, QMessageBox, QCheckBox, QGroupBox, QDoubleSpinBox,
    QDialog, QFileDialog, QScrollArea, QFrame, QGridLayout, QSizePolicy
)
from qgis.PyQt.QtGui import QColor, QIcon
try:
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction
from qgis.core import (
    QgsProject, QgsVectorLayer, QgsFeature, QgsGeometry, QgsRectangle,
    QgsCoordinateTransform, QgsWkbTypes, QgsSpatialIndex, QgsDistanceArea,
    QgsPointXY, QgsSnappingConfig, QgsTolerance, Qgis
)
from qgis.gui import QgsRubberBand, QgsMapTool, QgsSnapIndicator
def _get_geometry_boundary(geom):
    if not geom or geom.isEmpty():
        return QgsGeometry()
    try:
        cg = geom.constGet()
        if cg is not None and hasattr(cg, 'boundary'):
            b = cg.boundary()
            if b is not None:
                return QgsGeometry(b)
    except Exception as _exc:
        _ignore_exc(_exc)
    try:
        b = geom.convertToType(QgsWkbTypes.GeometryType.LineGeometry, False)
        if b and not b.isEmpty():
            return b
    except Exception as _exc:
        _ignore_exc(_exc)
    return QgsGeometry()

def _ignore_exc(_exc):
    return None

def is_valid_qgis_obj(obj):
    """
    Verifica com segurança absoluta se um objeto PyQGIS/SIP (QgsVectorLayer, QgsFeature, etc.)
    continua válido na memória e não foi eliminado do lado do C++.
    """
    if obj is None:
        return False
    try:
        from qgis.PyQt.sip import isdeleted
        if isdeleted(obj):
            return False
    except Exception:
        try:
            import sip
            if sip.isdeleted(obj):
                return False
        except Exception as _exc:
            _ignore_exc(_exc)
    try:
        if hasattr(obj, 'isValid'):
            return bool(obj.isValid())
        return True
    except (RuntimeError, ReferenceError, AttributeError):
        return False

class QGISTopologyFixerPlugin:

    def __init__(self, iface):
        self.iface = iface
        self.dock = None

    def initGui(self):
        icon_path = os.path.join(os.path.dirname(__file__), "icon.png")
        self.action = QAction("🔍 Topology Checker & Fixer", self.iface.mainWindow())
        if os.path.exists(icon_path):
            self.action.setIcon(QIcon(icon_path))
        self.action.setStatusTip("Topology Checker & Fixer — Vector Layer Topological Audit & Remediation")
        self.action.setToolTip("Topology Checker & Fixer — Vector Layer Topological Audit & Remediation")
        self.action.triggered.connect(self.run)

        # Registo nativo na Aba/Menu Vetor (Vector) do QGIS
        registered = False
        if hasattr(self.iface, 'addPluginToVectorMenu'):
            try:
                self.iface.addPluginToVectorMenu("Topology Checker & Fixer", self.action)
                registered = True
            except Exception as _exc:
                _ignore_exc(_exc)

        if not registered and hasattr(self.iface, 'vectorMenu'):
            try:
                vm = self.iface.vectorMenu()
                if vm:
                    vm.addAction(self.action)
                    registered = True
            except Exception as _exc:
                _ignore_exc(_exc)

        if not registered:
            try:
                self.iface.addPluginToMenu("&Vetor", self.action)
            except Exception:
                self.iface.addPluginToMenu("&Vector", self.action)

        try:
            self.iface.addVectorToolBarIcon(self.action)
        except Exception as _exc:
            _ignore_exc(_exc)

    def unload(self):
        try:
            if hasattr(self.iface, 'removePluginVectorMenu'):
                self.iface.removePluginVectorMenu("Topology Checker & Fixer", self.action)
            elif hasattr(self.iface, 'vectorMenu'):
                vm = self.iface.vectorMenu()
                if vm:
                    vm.removeAction(self.action)
            else:
                self.iface.removePluginMenu("&Vetor", self.action)
                self.iface.removePluginMenu("&Vector", self.action)
        except Exception as _exc:
            _ignore_exc(_exc)

        try:
            self.iface.removeVectorToolBarIcon(self.action)
        except Exception as _exc:
            _ignore_exc(_exc)

        if self.dock:
            self.iface.removeDockWidget(self.dock)

    def run(self):
        if not self.dock:
            self.dock = QGISTopologyFixerDock(self.iface)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.dock.raise_()


class AttributeCompareDialog(QDialog):
    def __init__(self, parent, layer, feat1, feat2, err):
        super().__init__(parent)
        self.parent_dock = parent
        self.layer = layer
        self.feat1 = feat1
        self.feat2 = feat2
        self.err = err
        self.selected_action = None
        self.pk_idxs = set()
        try:
            if hasattr(layer, 'dataProvider') and layer.dataProvider():
                self.pk_idxs = set(layer.dataProvider().pkAttributeIndexes())
        except Exception as _exc:
            _ignore_exc(_exc)
        self.edited_attrs1 = list(feat1.attributes())
        self.edited_attrs2 = list(feat2.attributes())
        self.modified_idxs1 = set()
        self.modified_idxs2 = set()
        self.setWindowTitle(f"Compare Attributes: FID {feat1.id()} vs FID {feat2.id()}")
        self.resize(820, 520)
        self.setup_ui()

    def _is_filled(self, val):
        if val is None:
            return False
        s = str(val).strip()
        return s != "" and s != "NULL"

    def _refresh_row_visuals(self, row_idx):
        val1 = self.edited_attrs1[row_idx] if row_idx < len(self.edited_attrs1) else None
        val2 = self.edited_attrs2[row_idx] if row_idx < len(self.edited_attrs2) else None
        str1 = str(val1) if val1 is not None else ""
        str2 = str(val2) if val2 is not None else ""

        item_field = self.table.item(row_idx, 0)
        item1 = self.table.item(row_idx, 1)
        item2 = self.table.item(row_idx, 3)

        if item1:
            item1.setText(str1)
            if row_idx in self.modified_idxs1:
                item1.setBackground(QColor(200, 235, 255))
            elif self._is_filled(val1):
                item1.setBackground(QColor(230, 255, 230))
            else:
                item1.setBackground(QColor(255, 255, 255))

        if item2:
            item2.setText(str2)
            if row_idx in self.modified_idxs2:
                item2.setBackground(QColor(200, 235, 255))
            elif self._is_filled(val2):
                item2.setBackground(QColor(230, 255, 230))
            else:
                item2.setBackground(QColor(255, 255, 255))

        if item_field:
            if str1 != str2 and (self._is_filled(val1) or self._is_filled(val2)):
                item_field.setBackground(QColor(255, 255, 200))
            else:
                item_field.setBackground(QColor(255, 255, 255))

    def copy_field_1_to_2(self, row_idx):
        if row_idx in self.pk_idxs:
            return
        if row_idx < len(self.edited_attrs1) and row_idx < len(self.edited_attrs2):
            self.edited_attrs2[row_idx] = self.edited_attrs1[row_idx]
            self.modified_idxs2.add(row_idx)
            self._refresh_row_visuals(row_idx)

    def copy_field_2_to_1(self, row_idx):
        if row_idx in self.pk_idxs:
            return
        if row_idx < len(self.edited_attrs1) and row_idx < len(self.edited_attrs2):
            self.edited_attrs1[row_idx] = self.edited_attrs2[row_idx]
            self.modified_idxs1.add(row_idx)
            self._refresh_row_visuals(row_idx)

    def setup_ui(self):
        layout = QVBoxLayout()

        info = QLabel(
            f"<b>Duplicate Feature Detection:</b> Features <b>FID {self.feat1.id()}</b> and <b>FID {self.feat2.id()}</b> have identical geometries.<br>"
            f"Use <b>⬅</b> or <b>➔</b> on any row to copy a field value from one feature to the other before keeping/merging."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        fields = self.layer.fields()
        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels([
            "Attribute Field",
            f"Feature FID {self.feat1.id()}",
            "Copy (Same Row)",
            f"Feature FID {self.feat2.id()}"
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        self.table.setRowCount(len(fields))
        for i, field in enumerate(fields):
            val1 = self.edited_attrs1[i] if i < len(self.edited_attrs1) else ""
            val2 = self.edited_attrs2[i] if i < len(self.edited_attrs2) else ""

            str1 = str(val1) if val1 is not None else ""
            str2 = str(val2) if val2 is not None else ""

            item_field = QTableWidgetItem(field.name())
            item_field.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)

            item1 = QTableWidgetItem(str1)
            item1.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)

            item2 = QTableWidgetItem(str2)
            item2.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)

            self.table.setItem(i, 0, item_field)
            self.table.setItem(i, 1, item1)

            cell_w = QWidget()
            cell_l = QHBoxLayout(cell_w)
            cell_l.setContentsMargins(4, 1, 4, 1)
            cell_l.setSpacing(4)

            btn_left = QPushButton("⬅")
            btn_left.setFixedWidth(32)
            btn_left.setToolTip(f"Copy '{field.name()}' from FID {self.feat2.id()} into FID {self.feat1.id()}")
            btn_left.clicked.connect(lambda _chk=False, r=i: self.copy_field_2_to_1(r))

            btn_right = QPushButton("➔")
            btn_right.setFixedWidth(32)
            btn_right.setToolTip(f"Copy '{field.name()}' from FID {self.feat1.id()} into FID {self.feat2.id()}")
            btn_right.clicked.connect(lambda _chk=False, r=i: self.copy_field_1_to_2(r))

            if i in self.pk_idxs:
                btn_left.setEnabled(False)
                btn_right.setEnabled(False)
                btn_left.setToolTip("Primary key field cannot be overwritten")
                btn_right.setToolTip("Primary key field cannot be overwritten")

            cell_l.addWidget(btn_left)
            cell_l.addWidget(btn_right)
            self.table.setCellWidget(i, 2, cell_w)
            self.table.setItem(i, 3, item2)
            self._refresh_row_visuals(i)

        layout.addWidget(self.table)

        btn_layout_1 = QHBoxLayout()
        btn_keep1 = QPushButton(f"👑 Keep FID {self.feat1.id()} (Delete FID {self.feat2.id()})")
        btn_keep1.clicked.connect(lambda _checked=False: self.keep_feat1())
        btn_layout_1.addWidget(btn_keep1)

        btn_keep2 = QPushButton(f"👑 Keep FID {self.feat2.id()} (Delete FID {self.feat1.id()})")
        btn_keep2.clicked.connect(lambda _checked=False: self.keep_feat2())
        btn_layout_1.addWidget(btn_keep2)
        layout.addLayout(btn_layout_1)

        btn_layout_2 = QHBoxLayout()
        btn_merge1 = QPushButton(f"🔀 Merge Missing into FID {self.feat1.id()} (Delete FID {self.feat2.id()})")
        btn_merge1.setStyleSheet("font-weight: bold; background-color: #2b5c8f; color: white; padding: 5px;")
        btn_merge1.clicked.connect(lambda _checked=False: self.merge_and_keep1())
        btn_layout_2.addWidget(btn_merge1)

        btn_merge2 = QPushButton(f"🔀 Merge Missing into FID {self.feat2.id()} (Delete FID {self.feat1.id()})")
        btn_merge2.setStyleSheet("font-weight: bold; background-color: #2b5c8f; color: white; padding: 5px;")
        btn_merge2.clicked.connect(lambda _checked=False: self.merge_and_keep2())
        btn_layout_2.addWidget(btn_merge2)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(lambda _checked=False: self.reject())
        btn_layout_2.addWidget(btn_cancel)
        layout.addLayout(btn_layout_2)

        self.setLayout(layout)

    def keep_feat1(self):
        self.selected_action = "keep_1"
        self.accept()

    def keep_feat2(self):
        self.selected_action = "keep_2"
        self.accept()

    def merge_and_keep1(self):
        self.selected_action = "merge_1"
        self.accept()

    def merge_and_keep2(self):
        self.selected_action = "merge_2"
        self.accept()

class DangleContinuationTool(QgsMapTool):
    def __init__(self, canvas, iface, layer, fid, dangle_xy, dock=None, err=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.iface = iface
        self.layer = layer
        self.fid = fid
        self.dangle_xy = dangle_xy
        self.dock = dock
        self.err = err
        self.points = [dangle_xy]
        
        # 1. Start editing on layer
        if self.layer and not self.layer.isEditable():
            self.layer.startEditing()
            
        # 2. Configure and Enable Snapping across all layers
        try:
            snap_cfg = QgsProject.instance().snappingConfig()
            snap_cfg.setEnabled(True)
            snap_cfg.setMode(QgsSnappingConfig.SnappingMode.AllLayers)
            snap_cfg.setTypeFlag(QgsSnappingConfig.SnappingType.VertexAndSegment)
            try:
                snap_cfg.setTolerance(12.0)
                snap_cfg.setUnits(QgsTolerance.UnitType.Pixels)
            except Exception as _exc:
                _ignore_exc(_exc)
            QgsProject.instance().setSnappingConfig(snap_cfg)
        except Exception as _exc:
            _ignore_exc(_exc)

        # 3. Dashed RubberBand attached to dangle vertex
        self.rubber_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
        self.rubber_band.setColor(QColor(255, 30, 30, 255))
        self.rubber_band.setWidth(2)
        try:
            self.rubber_band.setLineStyle(Qt.PenStyle.DashLine)
        except Exception as _exc:
            _ignore_exc(_exc)
        self.rubber_band.addPoint(dangle_xy, True)

        # 4. Snap Indicator
        self.snap_indicator = None
        try:
            self.snap_indicator = QgsSnapIndicator(self.canvas)
        except Exception as _exc:
            _ignore_exc(_exc)

    def canvasMoveEvent(self, e):
        curr_pt = self.toMapCoordinates(e.pos())
        try:
            match = self.canvas.snappingUtils().snapToMap(e.pos())
            if match.isValid():
                curr_pt = match.point()
                if self.snap_indicator:
                    self.snap_indicator.setMatch(match)
            else:
                if self.snap_indicator:
                    self.snap_indicator.setMatch(match)
        except Exception as _exc:
            _ignore_exc(_exc)

        # Update rubberband line connecting last fixed vertices + live cursor
        if self.rubber_band:
            self.rubber_band.reset(QgsWkbTypes.GeometryType.LineGeometry)
            for p in self.points:
                self.rubber_band.addPoint(p, False)
            self.rubber_band.addPoint(curr_pt, True)

    def canvasPressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            pt = self.toMapCoordinates(e.pos())
            try:
                match = self.canvas.snappingUtils().snapToMap(e.pos())
                if match.isValid():
                    pt = match.point()
            except Exception as _exc:
                _ignore_exc(_exc)
            self.points.append(pt)
            if self.rubber_band:
                self.rubber_band.addPoint(pt, True)
        elif e.button() == Qt.MouseButton.RightButton:
            self.finish_digitizing()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_digitizing()
        elif e.key() == Qt.Key.Key_Escape:
            self.deactivate()

    def finish_digitizing(self):
        if len(self.points) >= 2:
            feat = self.layer.getFeature(self.fid)
            if feat and feat.isValid():
                g_orig = feat.geometry()
                if g_orig and not g_orig.isEmpty():
                    raw_pts = [QgsPointXY(v.x(), v.y()) for v in g_orig.vertices()]
                    if raw_pts:
                        p_d = self.dangle_xy
                        d_start = (raw_pts[0].x() - p_d.x())**2 + (raw_pts[0].y() - p_d.y())**2
                        d_end = (raw_pts[-1].x() - p_d.x())**2 + (raw_pts[-1].y() - p_d.y())**2
                        
                        if d_end <= d_start:
                            new_pts = raw_pts + self.points[1:]
                        else:
                            new_pts = list(reversed(self.points[1:])) + raw_pts
                        
                        is_multi = False
                        try:
                            if g_orig.isMultipart() or (hasattr(self.layer, 'wkbType') and QgsWkbTypes.isMultiType(self.layer.wkbType())):
                                is_multi = True
                        except Exception as _exc:
                            _ignore_exc(_exc)

                        if is_multi:
                            new_geom = QgsGeometry.fromMultiPolylineXY([new_pts])
                        else:
                            new_geom = QgsGeometry.fromPolylineXY(new_pts)
                        if new_geom and not new_geom.isEmpty():
                            self.layer.changeGeometry(self.fid, new_geom)
                            c = self.layer.commitChanges()
                            if self.dock and self.err:
                                self.dock.mark_as_fixed(self.err, "🧲 Snap / Alinhar")
                            else:
                                self.layer.triggerRepaint()
        
        self.deactivate()

    def deactivate(self):
        if self.rubber_band:
            try:
                self.rubber_band.reset()
                self.canvas.scene().removeItem(self.rubber_band)
            except Exception as _exc:
                _ignore_exc(_exc)
            self.rubber_band = None
        if self.snap_indicator:
            try:
                self.snap_indicator.setMatch(match=None)
            except Exception as _exc:
                _ignore_exc(_exc)
            self.snap_indicator = None
        
        if self.iface:
            try:
                self.iface.mapCanvas().unsetMapTool(self)
            except Exception as _exc:
                _ignore_exc(_exc)
        super().deactivate()




class ErrorRectanglePickerMapTool(QgsMapTool):
    def __init__(self, canvas, callback):
        super().__init__(canvas)
        self.canvas = canvas
        self.callback = callback
        self.start_pt = None
        self.rubber_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.rubber_band.setColor(QColor(0, 120, 215, 255))      # Vivid Blue border
        self.rubber_band.setFillColor(QColor(0, 120, 215, 60))   # Translucent blue fill
        self.rubber_band.setWidth(2)
        try:
            self.setCursor(Qt.CursorShape.CrossCursor)
        except Exception as _exc:
            _ignore_exc(_exc)

    def canvasPressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.start_pt = self.toMapCoordinates(e.pos())
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        e.accept()

    def canvasMoveEvent(self, e):
        if self.start_pt:
            curr_pt = self.toMapCoordinates(e.pos())
            rect = QgsRectangle(self.start_pt, curr_pt)
            self.rubber_band.setToGeometry(QgsGeometry.fromRect(rect), None)
            self.rubber_band.show()
        e.accept()

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.start_pt:
            end_pt = self.toMapCoordinates(e.pos())
            rect = QgsRectangle(self.start_pt, end_pt)
            rect_geom = QgsGeometry.fromRect(rect)
            self.start_pt = None
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
            if self.callback and rect_geom and not rect_geom.isEmpty() and rect_geom.area() > 0:
                self.callback(rect_geom)
        e.accept()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.start_pt = None
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        e.accept()

    def deactivate(self):
        self.start_pt = None
        if self.rubber_band:
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        super().deactivate()


class ErrorPolygonPickerMapTool(QgsMapTool):



    def canvasReleaseEvent(self, e):
        e.accept()



    def __init__(self, canvas, callback):
        super().__init__(canvas)
        self.canvas = canvas
        self.callback = callback
        self.points = []
        self.rubber_band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.rubber_band.setColor(QColor(255, 140, 0, 255))      # Vivid Orange border
        self.rubber_band.setFillColor(QColor(255, 140, 0, 80))   # Translucent orange fill
        self.rubber_band.setWidth(2)







    def canvasPressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            pt = self.toMapCoordinates(e.pos())
            self.points.append(pt)
            self.update_rubber_band()
        elif e.button() == Qt.MouseButton.RightButton:
            if len(self.points) >= 3:
                poly_geom = QgsGeometry.fromPolygonXY([self.points])
                self.points = []
                self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
                if self.callback:
                    self.callback(poly_geom)
            else:
                self.points = []
                self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)

    def canvasMoveEvent(self, e):
        if self.points:
            curr_pt = self.toMapCoordinates(e.pos())
            temp_poly = self.points + [curr_pt]
            self.rubber_band.setToGeometry(QgsGeometry.fromPolygonXY([temp_poly]), None)
            self.rubber_band.show()

    def update_rubber_band(self):
        if self.points:
            self.rubber_band.setToGeometry(QgsGeometry.fromPolygonXY([self.points]), None)
            self.rubber_band.show()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.points = []
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)

    def deactivate(self):
        if self.rubber_band:
            self.rubber_band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        super().deactivate()


class TopologyRulesDialog(QDialog):
    @staticmethod
    def get_project_rules():
        try:
            val, ok = QgsProject.instance().readEntry("TopologyFixer", "active_rules_json", "")
            if ok and val:
                return json.loads(val)
        except Exception as e:
            print(f"Error loading project rules: {e}")
        return []

    def __init__(self, parent=None, current_layer=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ Topology Rules Manager")
        self.resize(750, 480)
        self.current_layer = current_layer
        self.rules = []
        self.setup_ui()
        self.load_rules_from_project()

    def setup_ui(self):
        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        lbl_info = QLabel(
            "<b>Project Topology Rules Configuration</b><br>"
            "<span style='color: #57606a;'>Define spatial consistency rules and geometric constraints tailored to the geometry type of each layer (Lines, Polygons, or Points).</span>"
        )
        lbl_info.setWordWrap(True)
        layout.addWidget(lbl_info)

        box_add = QGroupBox("Add New Topology Rule")
        grid_add = QHBoxLayout()
        grid_add.setContentsMargins(10, 14, 10, 10)
        grid_add.setSpacing(8)

        self.combo_layer_a = QComboBox()
        self.combo_rule_type = QComboBox()
        self.combo_layer_b = QComboBox()
        self.combo_layer_b.setEnabled(False)

        self.refresh_layer_combos()

        self.combo_layer_a.currentIndexChanged.connect(self.on_layer_a_changed)
        self.combo_rule_type.currentIndexChanged.connect(self.on_rule_type_changed)

        self.on_layer_a_changed()

        btn_add = QPushButton("➕ Add Rule")
        btn_add.setStyleSheet("font-weight: bold; background-color: #0969da; color: white; border: 1px solid #0550ae; border-radius: 4px; padding: 5px 14px;")
        btn_add.clicked.connect(self.add_rule)

        grid_add.addWidget(QLabel("Layer:"))
        grid_add.addWidget(self.combo_layer_a, 1)
        grid_add.addWidget(QLabel("Rule:"))
        grid_add.addWidget(self.combo_rule_type, 2)
        grid_add.addWidget(QLabel("Layer B:"))
        grid_add.addWidget(self.combo_layer_b, 1)
        grid_add.addWidget(btn_add)

        box_add.setLayout(grid_add)
        layout.addWidget(box_add)

        self.table_rules = QTableWidget()
        self.table_rules.setColumnCount(4)
        self.table_rules.setHorizontalHeaderLabels(["Topology Rule", "Main Layer (A)", "Secondary Layer (B)", "Actions"])
        self.table_rules.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table_rules.setAlternatingRowColors(True)
        layout.addWidget(self.table_rules)

        row_btn = QHBoxLayout()
        btn_clear = QPushButton("🧹 Clear All Rules")
        btn_clear.clicked.connect(self.clear_all_rules)
        row_btn.addWidget(btn_clear)

        row_btn.addStretch(1)

        btn_save = QPushButton("💾 Save & Close")
        btn_save.setStyleSheet("font-weight: bold; background-color: #1f883d; color: white; border: 1px solid #1a7f37; border-radius: 4px; padding: 6px 16px;")
        btn_save.clicked.connect(self.save_rules_to_project)
        row_btn.addWidget(btn_save)

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        row_btn.addWidget(btn_close)

        layout.addLayout(row_btn)
        self.setLayout(layout)

    def refresh_layer_combos(self):
        self.combo_layer_a.clear()
        self.combo_layer_b.clear()
        self.combo_layer_b.addItem("None (Same Layer)", None)

        try:
            layers = list(QgsProject.instance().mapLayers().values())
        except Exception:
            layers = []

        for layer in layers:
            if is_valid_qgis_obj(layer) and isinstance(layer, QgsVectorLayer):
                try:
                    self.combo_layer_a.addItem(layer.name(), layer.id())
                    self.combo_layer_b.addItem(layer.name(), layer.id())
                except Exception as _exc:
                    _ignore_exc(_exc)

        if is_valid_qgis_obj(self.current_layer):
            try:
                idx = self.combo_layer_a.findData(self.current_layer.id())
                if idx >= 0:
                    self.combo_layer_a.setCurrentIndex(idx)
            except Exception as _exc:
                _ignore_exc(_exc)

    def on_layer_a_changed(self):
        layer_a_id = self.combo_layer_a.currentData()
        if not layer_a_id:
            return

        try:
            layer_a = QgsProject.instance().mapLayer(layer_a_id)
        except Exception:
            layer_a = None

        if not is_valid_qgis_obj(layer_a) or not isinstance(layer_a, QgsVectorLayer):
            return

        is_line = QGISTopologyFixerDock.is_line_layer(layer_a)
        is_poly = QGISTopologyFixerDock.is_polygon_layer(layer_a)

        self.combo_rule_type.blockSignals(True)
        self.combo_rule_type.clear()

        if is_line:
            # Regras nativas exclusivas para CAMADAS DE LINHAS
            self.combo_rule_type.addItems([
                "Must not have dangles",
                "Must not have pseudo-nodes",
                "Must not intersect without node",
                "Must not have duplicates",
                "Must not be multi-part (MultiLineString)",
                "Must not have redundant / collinear vertices",
                "Must contain valid geometries (OGC)",
                "Must overlap with (Layer B)",
                "Must be covered by (Layer B)",
                "Line intersection with Layer B"
            ])
        elif is_poly:
            # Regras nativas exclusivas para CAMADAS DE POLÍGONOS
            self.combo_rule_type.addItems([
                "Must not overlap",
                "Must not have gaps",
                "Must contain valid geometries (OGC)",
                "Must not have duplicates",
                "Must not be multi-part (MultiPolygon)",
                "Must not have redundant vertices / slivers",
                "Must overlap with (Layer B)",
                "Must be covered by (Layer B)"
            ])
        else:
            # Regras para CAMADAS DE PONTOS (exceto Must be covered by boundary of)
            self.combo_rule_type.addItems([
                "Must not have duplicates",
                "Must be coincident with (Layer B)",
                "Must be properly inside polygon (Layer B)",
                "Must be covered by line (Layer B)",
                "Must be covered by endpoint of (Layer B)",
                "Must not be multi-part (MultiPoint)"
            ])

        self.combo_rule_type.blockSignals(False)
        self.on_rule_type_changed()

    def on_rule_type_changed(self):
        rule_text = self.combo_rule_type.currentText()
        need_layer_b = (
            "Layer B" in rule_text
            or "(Layer B)" in rule_text
            or "Inter-camadas" in rule_text
            or "coberto por" in rule_text
            or "sobrepor com" in rule_text
            or "inter-camadas" in rule_text
            or "contido em" in rule_text
            or "coincident" in rule_text.lower()
            or "inside" in rule_text.lower()
            or "covered by" in rule_text.lower()
        )
        self.combo_layer_b.setEnabled(need_layer_b)

    def add_rule(self):
        layer_a_id = self.combo_layer_a.currentData()
        layer_a_name = self.combo_layer_a.currentText()
        rule_type = self.combo_rule_type.currentText()
        layer_b_id = self.combo_layer_b.currentData()
        layer_b_name = self.combo_layer_b.currentText() if self.combo_layer_b.isEnabled() else "N/A"

        if not layer_a_id:
            QMessageBox.warning(self, "Warning", "Select a primary layer for the rule.")
            return

        rule_item = {
            "layer_a_id": layer_a_id,
            "layer_a_name": layer_a_name,
            "rule_type": rule_type,
            "layer_b_id": layer_b_id,
            "layer_b_name": layer_b_name
        }

        for r in self.rules:
            if r["layer_a_id"] == layer_a_id and r["rule_type"] == rule_type and r["layer_b_id"] == layer_b_id:
                QMessageBox.information(self, "Info", "This rule is already in the audit list.")
                return

        self.rules.append(rule_item)
        self.populate_rules_table()

    def populate_rules_table(self):
        self.table_rules.setRowCount(0)
        for i, r in enumerate(self.rules):
            row = self.table_rules.rowCount()
            self.table_rules.insertRow(row)

            self.table_rules.setItem(row, 0, QTableWidgetItem(r["rule_type"]))
            self.table_rules.setItem(row, 1, QTableWidgetItem(r["layer_a_name"]))
            self.table_rules.setItem(row, 2, QTableWidgetItem(r["layer_b_name"]))

            btn_del = QPushButton("❌ Remove")
            btn_del.clicked.connect(lambda _, idx=i: self.remove_rule(idx))
            self.table_rules.setCellWidget(row, 3, btn_del)

    def remove_rule(self, index):
        if 0 <= index < len(self.rules):
            self.rules.pop(index)
            self.populate_rules_table()

    def clear_all_rules(self):
        self.rules = []
        self.populate_rules_table()

    def save_rules_to_project(self):
        try:
            json_str = json.dumps(self.rules, ensure_ascii=False)
            QgsProject.instance().writeEntry("TopologyFixer", "active_rules_json", json_str)
            QMessageBox.information(self, "Success", f"Successfully saved {len(self.rules)} topology rules in the QGIS project file!")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save rules to project: {e}")

    def load_rules_from_project(self):
        try:
            val, ok = QgsProject.instance().readEntry("TopologyFixer", "active_rules_json", "")
            if ok and val:
                self.rules = json.loads(val)
                self.populate_rules_table()
        except Exception as e:
            print(f"Error loading project rules: {e}")


class QGISTopologyFixerDock(QDockWidget):
    def get_target_errors_for_batch(self, category_key):
        selected_row_indices = set(item.row() for item in self.table.selectedItems()) if (hasattr(self, 'table') and self.table) else set()
        selected_matching_errors = []
        if selected_row_indices and hasattr(self, 'filtered_errors') and self.filtered_errors:
            for r_idx in selected_row_indices:
                if 0 <= r_idx < len(self.filtered_errors):
                    err = self.filtered_errors[r_idx]
                    if err and not self.is_error_fixed(err):
                        if self.get_normalized_category(err) == category_key:
                            selected_matching_errors.append(err)

        if selected_matching_errors:
            return selected_matching_errors, True

        all_matching_errors = [
            e for e in getattr(self, 'all_errors', [])
            if e and not self.is_error_fixed(e) and self.get_normalized_category(e) == category_key
        ]
        return all_matching_errors, False

    def connect_layer_selection_signal(self, layer):
        prev_layer = getattr(self, '_connected_select_layer', None)
        if prev_layer is not None:
            try:
                if is_valid_qgis_obj(prev_layer):
                    prev_layer.selectionChanged.disconnect(self.on_map_selection_changed)
            except Exception as _exc:
                _ignore_exc(_exc)
            self._connected_select_layer = None

        try:
            if is_valid_qgis_obj(layer) and hasattr(layer, 'selectionChanged'):
                layer.selectionChanged.connect(self.on_map_selection_changed)
                self._connected_select_layer = layer
        except Exception as _exc:
            _ignore_exc(_exc)


    

    def is_duplicate_at_pt(self, g1, g2, pt_xy, eps=None):
        if not g1 or not g2 or g1.isEmpty() or g2.isEmpty():
            return False
        if g1.equals(g2):
            return True
        if eps is None:
            crs = self.current_layer_a.crs() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid()) else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
            eps = 1e-7 if is_geo else 0.001

        pt_geom = QgsGeometry.fromPointXY(pt_xy)
        try:
            if g1.intersects(g2):
                inter = g1.intersection(g2)
                if inter and not inter.isEmpty():
                    wkb_flat = QgsWkbTypes.flatType(inter.wkbType())
                    geom_type = QgsWkbTypes.geometryType(wkb_flat)
                    if geom_type == QgsWkbTypes.GeometryType.LineGeometry or wkb_flat == QgsWkbTypes.Type.GeometryCollection:
                        if inter.distance(pt_geom) <= eps * 5.0:
                            for part in self.extract_all_points_or_lines(inter):
                                if part and not part.isEmpty() and part.dimension() == 1 and part.length() > eps and part.distance(pt_geom) <= eps * 5.0:
                                    return True
        except Exception as _exc:
            _ignore_exc(_exc)
        return False

    def insert_point_into_line_geom(self, line_geom, pt_geom, *args, **kwargs):
        if not is_valid_qgis_obj(line_geom) or line_geom.isEmpty() or not pt_geom or pt_geom.isEmpty():
            return line_geom

        px, py = None, None
        try:
            for v in pt_geom.vertices():
                px, py = v.x(), v.y()
                break
        except Exception as _exc:
            _ignore_exc(_exc)

        if px is None or py is None:
            px, py = self.get_xy(pt_geom)

        if px is None or py is None:
            return line_geom

        wkb_f = QgsWkbTypes.flatType(line_geom.wkbType())
        if wkb_f == QgsWkbTypes.Type.LineString:
            polyline = line_geom.asPolyline()
            if not polyline or len(polyline) < 2:
                return line_geom

            for p in polyline:
                if math.hypot(p.x() - px, p.y() - py) < 0.0001:
                    return line_geom

            best_idx = -1
            min_dist = 999999.0
            for i in range(len(polyline) - 1):
                p1 = polyline[i]
                p2 = polyline[i + 1]
                dx = p2.x() - p1.x()
                dy = p2.y() - p1.y()
                seg_len_sq = dx * dx + dy * dy
                if seg_len_sq < 1e-12:
                    continue

                t = max(0.0, min(1.0, ((px - p1.x()) * dx + (py - p1.y()) * dy) / seg_len_sq))
                proj_x = p1.x() + t * dx
                proj_y = p1.y() + t * dy

                dist = math.hypot(px - proj_x, py - proj_y)
                if dist < min_dist:
                    min_dist = dist
                    best_idx = i + 1

            if best_idx > 0:
                polyline.insert(best_idx, QgsPointXY(px, py))
                new_g = QgsGeometry.fromPolylineXY(polyline)
                if new_g and not new_g.isEmpty():
                    return new_g

        elif wkb_f == QgsWkbTypes.Type.MultiLineString:
            lines = line_geom.asMultiPolyline()
            new_lines = []
            modified = False
            for line in lines:
                if not line or len(line) < 2:
                    new_lines.append(line)
                    continue

                best_idx = -1
                min_dist = 999999.0
                for i in range(len(line) - 1):
                    p1 = line[i]
                    p2 = line[i + 1]
                    dx = p2.x() - p1.x()
                    dy = p2.y() - p1.y()
                    seg_len_sq = dx * dx + dy * dy
                    if seg_len_sq < 1e-12:
                        continue

                    t = max(0.0, min(1.0, ((px - p1.x()) * dx + (py - p1.y()) * dy) / seg_len_sq))
                    proj_x = p1.x() + t * dx
                    proj_y = p1.y() + t * dy

                    dist = math.hypot(px - proj_x, py - proj_y)
                    if dist < min_dist:
                        min_dist = dist
                        best_idx = i + 1

                if best_idx > 0 and not modified:
                    line_copy = list(line)
                    already = False
                    for p in line_copy:
                        if math.hypot(p.x() - px, p.y() - py) < 0.0001:
                            already = True
                            break
                    if not already:
                        line_copy.insert(best_idx, QgsPointXY(px, py))
                        new_lines.append(line_copy)
                        modified = True
                        continue
                new_lines.append(line)

            if modified:
                new_g = QgsGeometry.fromMultiPolylineXY(new_lines)
                if new_g and not new_g.isEmpty():
                    return new_g

        return line_geom

    def get_normalized_category(self, err_or_type):
        if not err_or_type:
            return 'other'
        if isinstance(err_or_type, dict):
            t = str(err_or_type.get('type', '')).lower()
            rt = str(err_or_type.get('rule_type', '')).lower()
            s = t + ' ' + rt
        else:
            s = str(err_or_type).lower()

        if 'dangle' in s or 'ponta solta' in s:
            return 'dangle'
        elif 'pseudo' in s:
            return 'pseudo_node'
        elif 'crossing' in s or 'intersect' in s or 'cruzamento' in s or 'auto-interseção' in s or 'laço' in s or ('node' in s and 'line' in s):
            return 'line_crossing'
        elif 'duplicate' in s or 'duplicad' in s or 'coincidente' in s:
            return 'duplicate'
        elif 'multi' in s:
            return 'multipart'
        elif 'redundant' in s or 'collinear' in s or 'colinear' in s or 'vértic' in s or 'vertic' in s or 'sliver' in s:
            return 'redundant_vertices'
        elif 'invalid' in s or 'inválid' in s or 'ogc' in s or 'geos' in s:
            return 'invalid_geometry'
        elif 'gap' in s or 'lacuna' in s:
            return 'gap'
        elif 'coincident' in s or 'coincide' in s:
            return 'coincident_with'
        elif 'endpoint' in s or 'extremidade' in s:
            return 'covered_by_endpoint'
        elif 'covered by line' in s or 'coberto por linha' in s or 'not covered by line' in s:
            return 'covered_by_line'
        elif 'overlap with' in s or 'sobrepor com' in s or 'must overlap' in s:
            return 'overlap_with'
        elif 'covered by' in s or 'coberto por' in s or 'must be covered' in s:
            return 'covered_by'
        elif 'inside' in s or 'contido' in s:
            return 'inside_polygon'
        elif 'overlap' in s or 'sobreposi' in s:
            return 'overlap'
        return 'other'

    def get_feature_by_fid(self, layer, fid, err_geom=None):
        if not is_valid_qgis_obj(layer):
            layer = getattr(self, 'current_layer_a', None)
        if not is_valid_qgis_obj(layer) and hasattr(self, 'combo_layer_a') and self.combo_layer_a and self.combo_layer_a.count() > 0:
            try:
                lyr_id = self.combo_layer_a.currentData()
                if lyr_id:
                    layer = QgsProject.instance().mapLayer(lyr_id)
            except Exception as _exc:
                _ignore_exc(_exc)

        if not is_valid_qgis_obj(layer):
            return None, None

        if fid is not None:
            try:
                from qgis.core import QgsFeatureRequest
                req = QgsFeatureRequest().setFilterFid(int(fid))
                for f in layer.getFeatures(req):
                    if f and f.isValid():
                        return f, layer
            except Exception as _exc:
                _ignore_exc(_exc)

            try:
                f = layer.getFeature(int(fid))
                if f and f.isValid():
                    return f, layer
            except Exception as _exc:
                _ignore_exc(_exc)

            try:
                for f in layer.getFeatures():
                    if f.id() == fid:
                        return f, layer
            except Exception as _exc:
                _ignore_exc(_exc)

        if err_geom and not err_geom.isEmpty():
            try:
                px, py = self.get_xy(err_geom)
                if px is None or py is None:
                    pts = self.extract_all_intersection_points(err_geom)
                    if pts:
                        px, py = self.get_xy(pts[0])

                if px is not None and py is not None:
                    p_geom = QgsGeometry.fromPointXY(QgsPointXY(px, py))
                    best_f = None
                    min_d = 999999.0
                    for f in layer.getFeatures():
                        g = f.geometry()
                        if g and not g.isEmpty():
                            d = g.distance(p_geom)
                            if d < min_d:
                                min_d = d
                                best_f = f
                    if best_f and min_d < 500.0:
                        return best_f, layer
            except Exception as _exc:
                _ignore_exc(_exc)

        return None, layer

    def create_line_geometry(self, pts_xy, ref_obj=None):
        if not pts_xy or len(pts_xy) < 2:
            return QgsGeometry()
        is_multi = False
        if ref_obj is not None:
            try:
                if hasattr(ref_obj, "wkbType"):
                    wkb = ref_obj.wkbType()
                    wkb_f = QgsWkbTypes.flatType(wkb)
                    is_multi = (wkb_f == QgsWkbTypes.Type.MultiLineString or QgsWkbTypes.isMultiType(wkb))
            except Exception as _exc:
                _ignore_exc(_exc)
        if is_multi:
            return QgsGeometry.fromMultiPolylineXY([pts_xy])
        else:
            return QgsGeometry.fromPolylineXY(pts_xy)

    def trim_line_at_distance(self, line_geom, target_dist, dangle_at_end):
        if not line_geom or line_geom.isEmpty():
            return line_geom
        total_len = line_geom.length()
        if total_len < 1e-9 or target_dist < 0 or target_dist > total_len:
            return line_geom

        polyline = self.extract_polyline_coords(line_geom)
        if polyline and len(polyline) >= 2:
            cum = [0.0]
            acc = 0.0
            for i in range(len(polyline) - 1):
                acc += math.hypot(polyline[i+1].x() - polyline[i].x(), polyline[i+1].y() - polyline[i].y())
                cum.append(acc)

            p_split = None
            split_seg_idx = 0
            for i in range(len(polyline) - 1):
                if cum[i] <= target_dist <= cum[i+1]:
                    seg_len = cum[i+1] - cum[i]
                    if seg_len > 1e-9:
                        t = (target_dist - cum[i]) / seg_len
                        sx = polyline[i].x() + t * (polyline[i+1].x() - polyline[i].x())
                        sy = polyline[i].y() + t * (polyline[i+1].y() - polyline[i].y())
                        p_split = QgsPointXY(sx, sy)
                        split_seg_idx = i
                        break

            if p_split:
                if dangle_at_end:
                    pts = polyline[:split_seg_idx+1] + [p_split]
                else:
                    pts = [p_split] + polyline[split_seg_idx+1:]

                clean_pts = self.clean_duplicate_points_xy(pts)
                if len(clean_pts) >= 2:
                    res_g = self.create_line_geometry(clean_pts, line_geom)
                    if res_g and not res_g.isEmpty():
                        return res_g

        return line_geom

    @staticmethod
    def is_line_layer(layer):
        if not is_valid_qgis_obj(layer) or not hasattr(layer, 'geometryType'):
            return False
        try:
            gt = layer.geometryType()
            if gt == 1 or str(gt) == '1' or getattr(gt, 'value', None) == 1:
                return True
            if gt == QgsWkbTypes.GeometryType.LineGeometry:
                return True
            try:
                if gt == Qgis.GeometryType.Line:
                    return True
            except Exception as _exc:
                _ignore_exc(_exc)
            s = str(gt).lower()
            return ('line' in s or '1' in s) and 'polygon' not in s
        except Exception:
            return False

    @staticmethod
    def is_polygon_layer(layer):
        if not is_valid_qgis_obj(layer) or not hasattr(layer, 'geometryType'):
            return False
        try:
            gt = layer.geometryType()
            if gt == 2 or str(gt) == '2' or getattr(gt, 'value', None) == 2:
                return True
            if gt == QgsWkbTypes.GeometryType.PolygonGeometry:
                return True
            try:
                if gt == Qgis.GeometryType.Polygon:
                    return True
            except Exception as _exc:
                _ignore_exc(_exc)
            s = str(gt).lower()
            return ('polygon' in s or '2' in s)
        except Exception:
            return False

    @staticmethod
    def is_point_layer(layer):
        if not is_valid_qgis_obj(layer) or not hasattr(layer, 'geometryType'):
            return False
        try:
            gt = layer.geometryType()
            if gt == 0 or str(gt) == '0' or getattr(gt, 'value', None) == 0:
                return True
            if gt == QgsWkbTypes.GeometryType.PointGeometry:
                return True
            try:
                if gt == Qgis.GeometryType.Point:
                    return True
            except Exception as _exc:
                _ignore_exc(_exc)
            s = str(gt).lower()
            return ('point' in s or '0' in s) and 'line' not in s and 'polygon' not in s
        except Exception:
            return False

    def __init__(self, iface):
        super().__init__("Topology Checker & Fixer", iface.mainWindow())
        self.iface = iface
        self.current_layer_a = None
        self.current_layer_b = None
        self.all_errors = []
        self.filtered_errors = []
        self.rubber_bands = []
        self.selection_rubber_band = None
        self.user_exceptions = set()
        self.user_fixed_signatures = set()
        self.user_action_applied = {}

        self.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        self.setup_ui()

    def clear_all_errors_and_map(self):
        self.all_errors = []
        self.filtered_errors = []
        self.clear_all_rubber_bands()
        if hasattr(self, 'table'):
            self.table.setRowCount(0)
        if hasattr(self, 'lbl_status'):
            self.lbl_status.setText("Error list and map highlights cleared.")

    def split_feature_line_by_point(self, feat_obj, p_geom, layer_obj=None):
        if not feat_obj or not feat_obj.isValid():
            return []

        px, py = self.get_xy(p_geom)
        if px is None or py is None:
            return []

        g_orig = feat_obj.geometry()
        if not g_orig or g_orig.isEmpty():
            return []

        g2d = self.make_2d_line_geom(g_orig)
        if not g2d or g2d.isEmpty():
            g2d = g_orig

        crs = layer_obj.crs() if (layer_obj and hasattr(layer_obj, 'crs')) else None
        is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
        eps_tol = 1e-5 if is_geo else 0.001
        snap_max_dist = 0.001 if is_geo else 2.0

        wkb_f = QgsWkbTypes.flatType(g2d.wkbType())

        if wkb_f == QgsWkbTypes.Type.LineString:
            polyline_pts = self.extract_polyline_coords(g2d)
            if not polyline_pts or len(polyline_pts) < 2:
                return []

            raw_pts = [(pt.x(), pt.y()) for pt in polyline_pts]

            vert_idx = -1
            for idx_p, (vx, vy) in enumerate(raw_pts):
                if math.hypot(vx - px, vy - py) <= eps_tol:
                    vert_idx = idx_p
                    break

            if vert_idx < 0:
                best_idx = -1
                min_dist = 999999.0
                for i in range(len(raw_pts) - 1):
                    x1, y1 = raw_pts[i]
                    x2, y2 = raw_pts[i + 1]
                    dx = x2 - x1
                    dy = y2 - y1
                    seg_len_sq = dx * dx + dy * dy
                    if seg_len_sq < 1e-12:
                        continue
                    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
                    proj_x = x1 + t * dx
                    proj_y = y1 + t * dy
                    dist = math.hypot(px - proj_x, py - proj_y)
                    if dist < min_dist:
                        min_dist = dist
                        best_idx = i + 1

                if best_idx > 0 and min_dist <= snap_max_dist:
                    raw_pts.insert(best_idx, (px, py))
                    vert_idx = best_idx

            if 0 < vert_idx < len(raw_pts) - 1:
                pts1 = [QgsPointXY(pt[0], pt[1]) for pt in raw_pts[:vert_idx + 1]]
                pts2 = [QgsPointXY(pt[0], pt[1]) for pt in raw_pts[vert_idx:]]
                g1 = QgsGeometry.fromPolylineXY(pts1)
                g2 = QgsGeometry.fromPolylineXY(pts2)
                if g1 and g2 and not g1.isEmpty() and not g2.isEmpty():
                    return [g1, g2]

        elif wkb_f == QgsWkbTypes.Type.MultiLineString:
            lines = g2d.asMultiPolyline()
            if lines:
                res = []
                for line_pts in lines:
                    raw_pts = [(pt.x(), pt.y()) for pt in line_pts]
                    vert_idx = -1
                    for idx_p, (vx, vy) in enumerate(raw_pts):
                        if math.hypot(vx - px, vy - py) <= eps_tol:
                            vert_idx = idx_p
                            break
                    if vert_idx < 0:
                        best_idx = -1
                        min_dist = 999999.0
                        for i in range(len(raw_pts) - 1):
                            x1, y1 = raw_pts[i]
                            x2, y2 = raw_pts[i + 1]
                            dx = x2 - x1
                            dy = y2 - y1
                            seg_len_sq = dx * dx + dy * dy
                            if seg_len_sq < 1e-12:
                                continue
                            t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
                            proj_x = x1 + t * dx
                            proj_y = y1 + t * dy
                            dist = math.hypot(px - proj_x, py - proj_y)
                            if dist < min_dist:
                                min_dist = dist
                                best_idx = i + 1
                        if best_idx > 0 and min_dist <= snap_max_dist:
                            raw_pts.insert(best_idx, (px, py))
                            vert_idx = best_idx
                    if 0 < vert_idx < len(raw_pts) - 1:
                        pts1 = [QgsPointXY(pt[0], pt[1]) for pt in raw_pts[:vert_idx + 1]]
                        pts2 = [QgsPointXY(pt[0], pt[1]) for pt in raw_pts[vert_idx:]]
                        g1 = QgsGeometry.fromPolylineXY(pts1)
                        g2 = QgsGeometry.fromPolylineXY(pts2)
                        if g1 and g2:
                            res.extend([g1, g2])
                    else:
                        res.append(QgsGeometry.fromPolylineXY([QgsPointXY(pt[0], pt[1]) for pt in raw_pts]))
                if len(res) > len(lines):
                    return res

        return []


    def open_rules_dialog(self):
        curr_a = self.current_layer_a if is_valid_qgis_obj(self.current_layer_a) else None
        if not curr_a and hasattr(self, 'combo_layer_a') and self.combo_layer_a and self.combo_layer_a.count() > 0:
            lid = self.combo_layer_a.currentData()
            if lid:
                curr_a = QgsProject.instance().mapLayer(lid)
        dlg = TopologyRulesDialog(self, current_layer=curr_a)
        dlg.exec()
        self.update_error_filter_combo()

    def get_default_action_for_type(self, err_or_type):
        if isinstance(err_or_type, dict):
            err_type = err_or_type.get('type', '')
        else:
            err_type = err_or_type
        cat = self.get_normalized_category({'type': err_type})
        if cat == 'dangle':
            return '📐 Extend / Trim / Snap'
        elif cat == 'pseudo_node':
            return '🔗 Dissolve Pseudo-Node'
        elif cat == 'line_crossing':
            return '📍 Shared Intersection Node'
        elif cat == 'invalid_geometry':
            return '🛠️ MakeValid (OGC)'
        elif cat == 'duplicate':
            return '👑 Duplicate Removal'
        elif cat == 'multipart':
            return '🧩 Multipart Explosion'
        elif cat == 'redundant_vertices':
            return '⚡ Collinear Vertices Clean'
        elif cat == 'gap':
            return '🔗 Gap Fill / Merge'
        elif cat == 'overlap':
            return '✂️ Overlap Subtraction'
        elif cat == 'covered_by':
            return '⚠️ Not Covered By Layer B'
        elif cat == 'overlap_with':
            return '⚠️ Does Not Overlap With Layer B'
        elif cat == 'coincident_with':
            return '🧲 Snap to Layer B Point'
        elif cat == 'covered_by_line':
            return '🧲 Snap to Layer B Line'
        elif cat == 'covered_by_endpoint':
            return '🧲 Snap to Line Endpoint'
        elif cat == 'inside_polygon':
            return '📍 Move Inside Polygon'
        return '⚡ Resolution Applied'

    def get_err_sig(self, err_or_type, f1_id=None, f2_id=None, geom=None, layer=None):
        if isinstance(err_or_type, dict):
            e = err_or_type
            err_type = e.get('type', '')
            f1_id = e.get('f1_id')
            f2_id = e.get('f2_id')
            geom = e.get('geom')
            lyr_a = e.get('layer_a')
            layer_id = lyr_a.id() if (is_valid_qgis_obj(lyr_a) and hasattr(lyr_a, 'id')) else None
        else:
            err_type = err_or_type
            layer_id = layer.id() if (is_valid_qgis_obj(layer) and hasattr(layer, 'id')) else None

        pt_key = None
        if geom and not geom.isEmpty():
            try:
                px, py = self.get_xy(geom)
                if px is not None and py is not None:
                    pt_key = (round(px, 3), round(py, 3))
                else:
                    cent = geom.centroid()
                    if cent and not cent.isEmpty():
                        px_c, py_c = self.get_xy(cent)
                        if px_c is not None and py_c is not None:
                            pt_key = (round(px_c, 3), round(py_c, 3))
            except Exception as _exc:
                _ignore_exc(_exc)

        return (err_type, layer_id, f1_id, f2_id, pt_key)

    def get_err_action_applied(self, err_or_type, f1_id=None, f2_id=None, geom=None, layer=None):
        if isinstance(err_or_type, dict):
            sig = self.get_err_sig(err_or_type)
            err_type = err_or_type.get('type')
            f1_id = err_or_type.get('f1_id')
            f2_id = err_or_type.get('f2_id')
            layer = err_or_type.get('layer_a')
            geom = err_or_type.get('geom')
        else:
            sig = self.get_err_sig(err_or_type, f1_id, f2_id, geom, layer)
            err_type = err_or_type

        if hasattr(self, 'user_action_applied') and sig in self.user_action_applied:
            return self.user_action_applied[sig]
        if hasattr(self, 'user_exceptions') and sig in self.user_exceptions:
            return '⚠️ Marcar como Exceção'
        if hasattr(self, 'user_fixed_signatures') and sig in self.user_fixed_signatures:
            return self.get_default_action_for_type(err_type)

        if f1_id is not None and f2_id is not None:
            sig_rev = self.get_err_sig(err_type, f2_id, f1_id, geom, layer)
            if hasattr(self, 'user_action_applied') and sig_rev in self.user_action_applied:
                return self.user_action_applied[sig_rev]
            if hasattr(self, 'user_exceptions') and sig_rev in self.user_exceptions:
                return '⚠️ Marcar como Exceção'
            if hasattr(self, 'user_fixed_signatures') and sig_rev in self.user_fixed_signatures:
                return self.get_default_action_for_type(err_type)

        return ''


    def save_error_backup(self, err):
        if not err or '_original_backup' in err:
            return
        try:
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', layer_a)
            f1_id = err.get('f1_id')
            f2_id = err.get('f2_id')

            backup = {
                'layer_a': layer_a,
                'layer_b': layer_b,
                'features': []
            }

            if is_valid_qgis_obj(layer_a) and f1_id is not None:
                try:
                    f1 = layer_a.getFeature(f1_id)
                    if is_valid_qgis_obj(f1):
                        backup['features'].append({
                            'layer': layer_a,
                            'fid': f1_id,
                            'geom': QgsGeometry(f1.geometry()),
                            'attrs': list(f1.attributes())
                        })
                except Exception as _exc:
                    _ignore_exc(_exc)

            if is_valid_qgis_obj(layer_b) and f2_id is not None and f2_id != f1_id:
                try:
                    f2 = layer_b.getFeature(f2_id)
                    if is_valid_qgis_obj(f2):
                        backup['features'].append({
                            'layer': layer_b,
                            'fid': f2_id,
                            'geom': QgsGeometry(f2.geometry()),
                            'attrs': list(f2.attributes())
                        })
                except Exception as _exc:
                    _ignore_exc(_exc)

            err['_original_backup'] = backup
        except Exception as e:
            print(f"Error in save_error_backup: {e}")

    def is_error_fixed(self, err):
        if not err or not isinstance(err, dict):
            return False
        st = err.get('status', 'Pendente')
        if st in ['Corrigido', 'Fixed', 'Resolved', 'Exceção', 'Exception', 'Exceção Permitida']:
            return True
        sig = self.get_err_sig(err)
        if hasattr(self, 'user_fixed_signatures') and sig in self.user_fixed_signatures:
            return True
        if hasattr(self, 'user_exceptions') and sig in self.user_exceptions:
            return True
        f1_id = err.get('f1_id')
        f2_id = err.get('f2_id')
        if f1_id is not None and f2_id is not None:
            sig_rev = self.get_err_sig(err.get('type'), f2_id, f1_id, err.get('geom'), err.get('layer_a'))
            if hasattr(self, 'user_fixed_signatures') and sig_rev in self.user_fixed_signatures:
                return True
            if hasattr(self, 'user_exceptions') and sig_rev in self.user_exceptions:
                return True
        return False

    def check_err_status(self, err_or_type, f1_id=None, f2_id=None, geom=None, layer=None):
        if isinstance(err_or_type, dict):
            sig = self.get_err_sig(err_or_type)
            err_type = err_or_type.get('type')
            f1_id = err_or_type.get('f1_id')
            f2_id = err_or_type.get('f2_id')
            layer = err_or_type.get('layer_a')
            geom = err_or_type.get('geom')
        else:
            sig = self.get_err_sig(err_or_type, f1_id, f2_id, geom, layer)
            err_type = err_or_type

        if hasattr(self, 'user_exceptions') and sig in self.user_exceptions:
            return 'Corrigido'
        if hasattr(self, 'user_fixed_signatures') and sig in self.user_fixed_signatures:
            return 'Corrigido'

        if f1_id is not None and f2_id is not None:
            sig_rev = self.get_err_sig(err_type, f2_id, f1_id, geom, layer)
            if hasattr(self, 'user_exceptions') and sig_rev in self.user_exceptions:
                return 'Corrigido'
            if hasattr(self, 'user_fixed_signatures') and sig_rev in self.user_fixed_signatures:
                return 'Corrigido'

        return 'Pendente'
    def setup_ui(self):
        main_widget = QWidget()
        main_widget.setObjectName("TopologyFixerMainWidget")
        
        # Professional QGIS HIG CSS Styling - Ultra-Compact & Space-Efficient
        main_widget.setStyleSheet("""
            QWidget#TopologyFixerMainWidget {
                font-family: 'Segoe UI', 'Ubuntu', 'Roboto', 'Helvetica Neue', Arial, sans-serif;
                font-size: 10px;
                color: #24292f;
                background-color: #ffffff;
            }
            QGroupBox {
                font-weight: bold;
                font-size: 10px;
                border: 1px solid #d0d7de;
                border-radius: 4px;
                margin-top: 4px;
                padding-top: 4px;
                background-color: #fafbfc;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 6px;
                padding: 0 3px;
                color: #1f2328;
            }
            QPushButton {
                border: 1px solid #d0d7de;
                border-radius: 3px;
                padding: 2px 4px;
                background-color: #f6f8fa;
                color: #24292f;
                font-weight: 500;
                min-height: 16px;
                font-size: 10px;
            }
            QPushButton:hover {
                background-color: #f3f4f6;
                border-color: #0969da;
                color: #0969da;
            }
            QPushButton:pressed {
                background-color: #ebecf0;
            }
            QPushButton#btn_audit {
                background-color: #1f883d;
                color: #ffffff;
                border: 1px solid #1a7f37;
                font-weight: bold;
                padding: 3px 8px;
                font-size: 10px;
                min-height: 18px;
            }
            QPushButton#btn_audit:hover {
                background-color: #1a7f37;
                color: #ffffff;
            }
            QPushButton#btn_rules {
                background-color: #0969da;
                color: #ffffff;
                border: 1px solid #0550ae;
                font-weight: bold;
                padding: 2px 6px;
                font-size: 10px;
                min-height: 16px;
            }
            QPushButton#btn_rules:hover {
                background-color: #0860ca;
                color: #ffffff;
            }
            QPushButton#btn_export_report {
                background-color: #1e3c72;
                color: #ffffff;
                border: 1px solid #142a52;
                font-weight: bold;
                padding: 2px 6px;
                font-size: 10px;
                min-height: 16px;
            }
            QPushButton#btn_export_report:hover {
                background-color: #142a52;
                color: #ffffff;
            }
            QComboBox, QDoubleSpinBox {
                border: 1px solid #d0d7de;
                border-radius: 3px;
                padding: 1px 3px;
                background-color: #ffffff;
                color: #000000;
                font-weight: bold;
                min-height: 16px;
                font-size: 10px;
            }
            QComboBox QAbstractItemView {
                background-color: #ffffff;
                color: #000000;
                font-weight: bold;
                selection-background-color: #0969da;
                selection-color: #ffffff;
            }
            QComboBox:focus, QDoubleSpinBox:focus {
                border-color: #0969da;
            }
            QTableWidget {
                border: 1px solid #d0d7de;
                border-radius: 3px;
                gridline-color: #f0f0f0;
                selection-background-color: #0969da;
                selection-color: #ffffff;
                alternate-background-color: #f8f9fa;
                font-size: 10px;
            }
            QHeaderView::section {
                background-color: #f3f4f6;
                font-weight: bold;
                color: #24292f;
                border: none;
                border-bottom: 2px solid #d0d7de;
                padding: 2px;
                font-size: 9px;
            }
            QCheckBox {
                spacing: 4px;
                font-size: 10px;
            }
        """)

        layout = QVBoxLayout()
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        # --- Grupo 1: Seleção de Camadas Vetoriais ---
        layer_group = QGroupBox("1. Layer Selection & Rules")
        layer_layout = QVBoxLayout()
        layer_layout.setContentsMargins(4, 6, 4, 4)
        layer_layout.setSpacing(3)

        row1 = QHBoxLayout()
        lbl_a = QLabel("Layer:")
        lbl_a.setStyleSheet("font-weight: 500;")
        row1.addWidget(lbl_a)
        self.combo_layer_a = QComboBox()
        self.combo_layer_a.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_layer_a.setStyleSheet(
            "QComboBox { color: #000000; background-color: #ffffff; } "
            "QComboBox QAbstractItemView { color: #000000; background-color: #ffffff; selection-background-color: #0969da; selection-color: #ffffff; }"
        )
        row1.addWidget(self.combo_layer_a, 1)

        btn_refresh = QPushButton("🔄")
        btn_refresh.setFixedWidth(22)
        btn_refresh.setToolTip("Refresh QGIS project layer list")
        btn_refresh.clicked.connect(self.refresh_layers)
        row1.addWidget(btn_refresh)
        layer_layout.addLayout(row1)

        btn_rules = QPushButton("⚙️ Configure Rules...")
        btn_rules.setObjectName("btn_rules")
        btn_rules.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn_rules.setToolTip("Configure QGIS Project Topology Rules (Step 1)")
        btn_rules.clicked.connect(self.open_rules_dialog)
        layer_layout.addWidget(btn_rules)

        layer_group.setLayout(layer_layout)
        layout.addWidget(layer_group)

        # --- Grupo 2: Tolerância e Execução da Auditoria ---
        tol_group = QGroupBox("2. Audit Execution")
        tol_layout = QVBoxLayout()
        tol_layout.setContentsMargins(4, 6, 4, 4)
        tol_layout.setSpacing(3)

        row_sens = QHBoxLayout()
        self.lbl_spin = QLabel("Sensitivity (m/m²):")
        self.lbl_spin.setStyleSheet("font-weight: 500;")
        row_sens.addWidget(self.lbl_spin)
        self.spin_min_area = QDoubleSpinBox()
        self.spin_min_area.setDecimals(4)
        self.spin_min_area.setRange(0.0001, 1000.0)
        self.spin_min_area.setValue(0.01)
        self.spin_min_area.setSingleStep(0.01)
        self.spin_min_area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.spin_min_area.setToolTip("Detection sensitivity. Defines the minimum threshold (m or m²) to report non-conformities.")
        row_sens.addWidget(self.spin_min_area)
        tol_layout.addLayout(row_sens)

        btn_audit = QPushButton("▶️ Run")
        btn_audit.setObjectName("btn_audit")
        btn_audit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn_audit.setToolTip("Run Topology Audit based on Step 1 rules")
        btn_audit.clicked.connect(lambda: self.audit_topology(validate_extent=False))
        tol_layout.addWidget(btn_audit)

        tol_group.setLayout(tol_layout)
        layout.addWidget(tol_group)

        # --- Grupo 3: Correções Rápidas em Lote (Batch Fixes) ---
        batch_group = QGroupBox("3. Batch Fixes")
        batch_grid = QGridLayout()
        batch_grid.setContentsMargins(4, 6, 4, 4)
        batch_grid.setSpacing(3)

        self.btn_batch_invalid = QPushButton("⚡ Fix Invalid")
        self.btn_batch_invalid.setToolTip("Applies makeValid() to all self-intersecting geometries")
        self.btn_batch_invalid.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_invalid.clicked.connect(self.batch_fix_invalid_geometries)
        batch_grid.addWidget(self.btn_batch_invalid, 0, 0)

        self.btn_batch_duplicates = QPushButton("⚡ Remove Duplicates")
        self.btn_batch_duplicates.setToolTip("Removes 100% coincident overlapping features")
        self.btn_batch_duplicates.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_duplicates.clicked.connect(self.batch_fix_duplicates)
        batch_grid.addWidget(self.btn_batch_duplicates, 0, 1)

        self.btn_batch_pseudonodes = QPushButton("⚡ Dissolve Pseudo-Nodes")
        self.btn_batch_pseudonodes.setToolTip("Unifies all line features connecting at 2-degree pseudo-nodes")
        self.btn_batch_pseudonodes.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_pseudonodes.clicked.connect(lambda _checked=False: self.batch_fix_pseudo_nodes())
        batch_grid.addWidget(self.btn_batch_pseudonodes, 1, 0)

        self.btn_batch_vertices = QPushButton("⚡ Clean Vertices")
        self.btn_batch_vertices.setToolTip("Removes redundant collinear vertices without altering shape")
        self.btn_batch_vertices.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_vertices.clicked.connect(lambda _checked=False: self.batch_fix_collinear_vertices())
        batch_grid.addWidget(self.btn_batch_vertices, 1, 1)

        self.btn_batch_crossings = QPushButton("⚡ Add Crossing Nodes")
        self.btn_batch_crossings.setToolTip("Inserts intersection vertices where lines cross without a shared node")
        self.btn_batch_crossings.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_crossings.clicked.connect(self.batch_fix_line_crossings)
        batch_grid.addWidget(self.btn_batch_crossings, 2, 0, 1, 2)

        self.btn_batch_multipart = QPushButton("🧩 Split Multi-Part")
        self.btn_batch_multipart.setToolTip("Splits all MultiLineString / MultiPolygon / MultiPoint features into single-part features")
        self.btn_batch_multipart.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_batch_multipart.clicked.connect(lambda _checked=False: self.batch_fix_multipart())
        batch_grid.addWidget(self.btn_batch_multipart, 3, 0, 1, 2)

        batch_group.setLayout(batch_grid)
        layout.addWidget(batch_group)

        # --- Grupo 4: Filtros e Visualização no Mapa ---
        filter_group = QGroupBox("4. Filters & Highlighting")
        filter_layout = QVBoxLayout()
        filter_layout.setContentsMargins(4, 6, 4, 4)
        filter_layout.setSpacing(3)

        self.combo_error_type = QComboBox()
        self.combo_error_type.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_error_type.setStyleSheet(
            "QComboBox { color: #000000; background-color: #ffffff; } "
            "QComboBox QAbstractItemView { color: #000000; background-color: #ffffff; selection-background-color: #0969da; selection-color: #ffffff; }"
        )
        self.combo_error_type.addItem("All Errors (Step 1 Rules)")
        self.combo_error_type.currentIndexChanged.connect(self.apply_error_filter)
        filter_layout.addWidget(self.combo_error_type)

        self.chk_highlight = QCheckBox("🔴 Highlight on Map")
        self.chk_highlight.setChecked(True)
        self.chk_highlight.toggled.connect(self.on_highlight_toggled)
        filter_layout.addWidget(self.chk_highlight)

        self.chk_show_resolved = QCheckBox("Show resolved errors")
        self.chk_show_resolved.setChecked(True)
        self.chk_show_resolved.toggled.connect(self.apply_error_filter)
        filter_layout.addWidget(self.chk_show_resolved)

        self.btn_export_report = QPushButton("📄 Export Report")
        self.btn_export_report.setObjectName("btn_export_report")
        self.btn_export_report.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_export_report.setToolTip("Generates a comprehensive topological audit report in HTML or CSV format")
        self.btn_export_report.clicked.connect(self.export_audit_report)

        self.btn_select_errors_tool = QToolButton()
        self.btn_select_errors_tool.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_select_errors_tool.setCheckable(True)
        self.btn_select_errors_tool.setText("🔺 Select Errors (Polygon)")
        self.btn_select_errors_tool.setToolTip("Click to toggle Polygon selection tool on map canvas.")
        
        self.current_select_mode = 'polygon'
        self.btn_select_errors_tool.clicked.connect(self.toggle_select_errors_tool)
        filter_layout.addWidget(self.btn_select_errors_tool)

        filter_layout.addWidget(self.btn_export_report)

        filter_group.setLayout(filter_layout)
        layout.addWidget(filter_group)

        # --- Tabela de Erros & Barra de Atalhos ---
        table_bar_widget = QWidget()
        table_bar_layout = QHBoxLayout(table_bar_widget)
        table_bar_layout.setContentsMargins(0, 2, 0, 2)
        table_bar_layout.setSpacing(4)

        self.btn_select_all = QPushButton("☑️ Select All")
        self.btn_select_all.setToolTip("Select all visible error rows in table")
        self.btn_select_all.clicked.connect(self.table_select_all)

        self.btn_deselect_all = QPushButton("⏹️ Deselect All")
        self.btn_deselect_all.setToolTip("Clear row selection in table")
        self.btn_deselect_all.clicked.connect(self.table_deselect_all)

        self.btn_invert_select = QPushButton("🔄 Invert")
        self.btn_invert_select.setToolTip("Invert row selection in table")
        self.btn_invert_select.clicked.connect(self.table_invert_selection)

        self.chk_show_only_selected = QCheckBox("👁️ Show Only Selected")
        self.chk_show_only_selected.setToolTip("Filter error table to show only currently selected items")
        self.chk_show_only_selected.toggled.connect(self.apply_error_filter)

        table_bar_layout.addWidget(self.btn_select_all)
        table_bar_layout.addWidget(self.btn_deselect_all)
        table_bar_layout.addWidget(self.btn_invert_select)
        table_bar_layout.addWidget(self.chk_show_only_selected)

        layout.addWidget(table_bar_widget)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["ID", "Issue Type", "Dimension", "Status", "Action / Resolution"])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(False)
        self.table.setSortingEnabled(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 28)
        self.table.setColumnWidth(2, 50)
        self.table.setColumnWidth(3, 65)

        self.table.itemSelectionChanged.connect(self.on_select_error)
        self.table.cellClicked.connect(self.on_cell_clicked_error)
        self.table.cellDoubleClicked.connect(self.on_double_click_error)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.open_context_menu)
        self.table.setMinimumHeight(150)
        layout.addWidget(self.table)

        # Status Label Rodapé
        self.lbl_status = QLabel("Click '⚙️ Configure...' to define rules or '▶️ Run'.")
        self.lbl_status.setStyleSheet("color: #444; font-style: italic; font-weight: 500; font-size: 9px;")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.lbl_status)

        main_widget.setLayout(layout)

        # Container Responsivo com QScrollArea
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(main_widget)

        self.setWidget(scroll)

    def on_layer_a_changed(self):
        layer_id = self.combo_layer_a.currentData()
        if not layer_id:
            return
        layer = QgsProject.instance().mapLayer(layer_id)
        if not layer or not isinstance(layer, QgsVectorLayer):
            return

        is_line = self.is_line_layer(layer)
        is_point = self.is_point_layer(layer)
        self.update_error_filter_combo()

        if is_line:
            if hasattr(self, "lbl_spin") and self.lbl_spin:
                self.lbl_spin.setText("Minimum Sensitivity (m):")
            if hasattr(self, "spin_min_area") and self.spin_min_area:
                self.spin_min_area.setToolTip("Detection sensitivity. Defines the minimum distance/length (m) for dangles and slits.")
            if hasattr(self, "btn_batch_invalid") and self.btn_batch_invalid:
                self.btn_batch_invalid.setVisible(True)
                self.btn_batch_invalid.setToolTip("Applies makeValid() to all self-intersecting lines")
            if hasattr(self, "btn_batch_duplicates") and self.btn_batch_duplicates:
                self.btn_batch_duplicates.setVisible(True)
                self.btn_batch_duplicates.setText("⚡ Remove Duplicate Lines")
                self.btn_batch_duplicates.setToolTip("Removes 100% coincident overlapping lines")
            if hasattr(self, "btn_batch_pseudonodes") and self.btn_batch_pseudonodes:
                self.btn_batch_pseudonodes.setVisible(True)
            if hasattr(self, "btn_batch_vertices") and self.btn_batch_vertices:
                self.btn_batch_vertices.setVisible(True)
                self.btn_batch_vertices.setText("⚡ Clean Vertices & Pseudo-Nodes")
                self.btn_batch_vertices.setToolTip("Removes redundant collinear nodes and unifies pseudo-nodes without altering shape")
            if hasattr(self, "btn_batch_crossings") and self.btn_batch_crossings:
                self.btn_batch_crossings.setVisible(True)
                self.btn_batch_crossings.setText("⚡ Add Crossing Nodes")
                self.btn_batch_crossings.setToolTip("Inserts intersection vertices where lines cross without a shared node")
            self.table.setHorizontalHeaderLabels(["ID", "Inconformity Type", "Comprimento (m)", "Status", "Action / Resolution"])
        elif is_point:
            if hasattr(self, "lbl_spin") and self.lbl_spin:
                self.lbl_spin.setText("Minimum Sensitivity (m):")
            if hasattr(self, "spin_min_area") and self.spin_min_area:
                self.spin_min_area.setToolTip("Sensibilidade de deteção para pontos. Define a distância mínima (m) para duplicados/proximidade (ex.: EMQ).")
            if hasattr(self, "btn_batch_invalid") and self.btn_batch_invalid:
                self.btn_batch_invalid.setVisible(False)
            if hasattr(self, "btn_batch_duplicates") and self.btn_batch_duplicates:
                self.btn_batch_duplicates.setVisible(True)
                self.btn_batch_duplicates.setText("⚡ Remove Duplicate Points")
                self.btn_batch_duplicates.setToolTip("Removes duplicate/proximate points within sensitivity threshold")
            if hasattr(self, "btn_batch_pseudonodes") and self.btn_batch_pseudonodes:
                self.btn_batch_pseudonodes.setVisible(False)
            if hasattr(self, "btn_batch_vertices") and self.btn_batch_vertices:
                self.btn_batch_vertices.setVisible(False)
            if hasattr(self, "btn_batch_crossings") and self.btn_batch_crossings:
                self.btn_batch_crossings.setVisible(False)
            self.table.setHorizontalHeaderLabels(["ID", "Inconformity Type", "Distance (m)", "Status", "Action / Resolution"])
        else:
            if hasattr(self, "lbl_spin") and self.lbl_spin:
                self.lbl_spin.setText("Minimum Sensitivity (m²):")
            if hasattr(self, "spin_min_area") and self.spin_min_area:
                self.spin_min_area.setToolTip("Sensibilidade de deteção. Define a área mínima (m²) para reportar sobreposições, lacunas e slivers. Valores < 0.01 m² ignoram ruído geométrico.")
            if hasattr(self, "btn_batch_invalid") and self.btn_batch_invalid:
                self.btn_batch_invalid.setVisible(True)
                self.btn_batch_invalid.setToolTip("Applies makeValid() to all self-intersecting geometries")
            if hasattr(self, "btn_batch_duplicates") and self.btn_batch_duplicates:
                self.btn_batch_duplicates.setVisible(True)
                self.btn_batch_duplicates.setText("⚡ Remove Duplicates")
                self.btn_batch_duplicates.setToolTip("Removes 100% coincident overlapping features")
            if hasattr(self, "btn_batch_pseudonodes") and self.btn_batch_pseudonodes:
                self.btn_batch_pseudonodes.setVisible(True)
            if hasattr(self, "btn_batch_vertices") and self.btn_batch_vertices:
                self.btn_batch_vertices.setVisible(True)
                self.btn_batch_vertices.setText("⚡ Clean Vertices")
                self.btn_batch_vertices.setToolTip("Removes redundant collinear vertices without altering shape")
            if hasattr(self, "btn_batch_crossings") and self.btn_batch_crossings:
                self.btn_batch_crossings.setVisible(False)
            self.table.setHorizontalHeaderLabels(["ID", "Inconformity Type", "Area (m²)", "Status", "Action / Resolution"])
        self.apply_error_filter()

    def toggle_second_layer(self, enabled):
        if hasattr(self, 'lbl_layer_b') and self.lbl_layer_b:
            self.lbl_layer_b.setEnabled(enabled)
        if hasattr(self, 'combo_layer_b') and self.combo_layer_b:
            self.combo_layer_b.setEnabled(enabled)

    def refresh_layers(self):
        self.combo_layer_a.clear()
        if hasattr(self, 'combo_layer_b') and self.combo_layer_b:
            self.combo_layer_b.clear()
        try:
            layers = list(QgsProject.instance().mapLayers().values())
        except Exception:
            layers = []
        for layer in layers:
            if is_valid_qgis_obj(layer) and isinstance(layer, QgsVectorLayer) and (self.is_polygon_layer(layer) or self.is_line_layer(layer) or self.is_point_layer(layer)):
                if self.is_polygon_layer(layer):
                    geom_type_str = " (Polígonos)"
                elif self.is_line_layer(layer):
                    geom_type_str = " (Linhas)"
                else:
                    geom_type_str = " (Pontos)"
                self.combo_layer_a.addItem(layer.name() + geom_type_str, layer.id())
                if hasattr(self, 'combo_layer_b') and self.combo_layer_b:
                    self.combo_layer_b.addItem(layer.name() + geom_type_str, layer.id())
        self.on_layer_a_changed()

    def make_valid_polygon_geom(self, geom):
        if not geom or geom.isNull() or geom.isEmpty():
            return None
        try:
            if not geom.isGeosValid():
                v_geom = geom.makeValid()
                if v_geom and not v_geom.isEmpty():
                    return v_geom
        except Exception as _exc:
            _ignore_exc(_exc)
        return geom

    def remove_small_holes_from_polygon(self, geom, layer=None, max_hole_area_m2=2.0):
        if not geom or geom.isEmpty():
            return geom

        wkb_type = QgsWkbTypes.flatType(geom.wkbType())
        target_layer = layer if (layer and hasattr(layer, 'crs')) else getattr(self, 'current_layer_a', None)

        if wkb_type == QgsWkbTypes.Type.MultiPolygon:
            clean_parts = []
            try:
                for part in geom.asMultiPolygon():
                    p_geom = QgsGeometry.fromPolygonXY(part)
                    clean_p = self.remove_small_holes_from_polygon(p_geom, target_layer, max_hole_area_m2)
                    if clean_p and not clean_p.isEmpty():
                        clean_parts.append(clean_p)
                if clean_parts:
                    return QgsGeometry.unaryUnion(clean_parts)
            except Exception:
                return geom

        if wkb_type != QgsWkbTypes.Type.Polygon:
            return geom

        try:
            poly_pts = geom.asPolygon()
            if not poly_pts:
                return geom

            exterior_ring = poly_pts[0]
            interior_rings = poly_pts[1:]

            if not interior_rings:
                return geom

            clean_interiors = []
            for hole_pts in interior_rings:
                hole_geom = QgsGeometry.fromPolygonXY([hole_pts])
                if hole_geom and not hole_geom.isEmpty():
                    hole_area_m2 = self.get_area_m2(hole_geom, target_layer)
                    if hole_area_m2 >= max_hole_area_m2:
                        clean_interiors.append(hole_pts)

            new_poly_pts = [exterior_ring] + clean_interiors
            cleaned_geom = QgsGeometry.fromPolygonXY(new_poly_pts)
            if cleaned_geom and not cleaned_geom.isEmpty():
                return cleaned_geom
        except Exception as _exc:
            _ignore_exc(_exc)

        return geom

    def clean_and_purify_polygon(self, geom, layer=None, min_area_m2=None, max_hole_area_m2=20.0):
        if min_area_m2 is None:
            min_area_m2 = self.spin_min_area.value() if hasattr(self, 'spin_min_area') else 0.01
        if not geom or geom.isNull() or geom.isEmpty():
            return None

        v_geom = geom if geom.isGeosValid() else geom.makeValid()
        if not v_geom or v_geom.isEmpty():
            return None

        polys = self.extract_all_polygons(v_geom)
        valid_polys = []

        target_layer = layer if (layer and hasattr(layer, 'crs')) else getattr(self, 'current_layer_a', None)
        for p in polys:
            if p and not p.isEmpty():
                if QgsWkbTypes.geometryType(p.wkbType()) == QgsWkbTypes.GeometryType.PolygonGeometry:
                    area_m2 = self.get_area_m2(p, target_layer)
                    if area_m2 >= min_area_m2:
                        p_hole_free = self.remove_small_holes_from_polygon(p, target_layer, max_hole_area_m2)
                        if p_hole_free and not p_hole_free.isEmpty():
                            valid_polys.append(p_hole_free)

        if not valid_polys:
            return None

        if len(valid_polys) == 1:
            merged = valid_polys[0]
        else:
            merged = QgsGeometry.unaryUnion(valid_polys)

        if not merged or merged.isEmpty():
            return None

        try:
            crs = target_layer.crs() if (target_layer and hasattr(target_layer, 'crs') and target_layer.crs() and target_layer.crs().isValid()) else None
            if crs and hasattr(crs, 'isGeographic') and crs.isGeographic():
                eps_simplify = 1e-7
                grid_size = 1e-7
            else:
                eps_simplify = 0.001
                grid_size = 0.001

            merged.removeDuplicateNodes(grid_size)
            simplified = merged.simplify(eps_simplify)
            if simplified and not simplified.isEmpty() and simplified.isGeosValid():
                merged = simplified
        except Exception as _exc:
            _ignore_exc(_exc)

        return merged

    
    def extract_all_line_endpoints(self, geom):
        pts = []
        if not geom or geom.isEmpty():
            return pts
        try:
            g2d = self.make_2d_line_geom(geom) if hasattr(self, 'make_2d_line_geom') else geom
            if not g2d or g2d.isEmpty():
                g2d = geom

            raw_pts = []
            wkb_flat = QgsWkbTypes.flatType(g2d.wkbType())
            if wkb_flat == QgsWkbTypes.Type.LineString:
                verts = list(g2d.vertices())
                if verts and len(verts) >= 2:
                    raw_pts.append(QgsPointXY(verts[0].x(), verts[0].y()))
                    raw_pts.append(QgsPointXY(verts[-1].x(), verts[-1].y()))
            elif wkb_flat == QgsWkbTypes.Type.MultiLineString:
                for part in g2d.constParts():
                    p_geom = QgsGeometry(part.clone())
                    verts = list(p_geom.vertices())
                    if verts and len(verts) >= 2:
                        raw_pts.append(QgsPointXY(verts[0].x(), verts[0].y()))
                        raw_pts.append(QgsPointXY(verts[-1].x(), verts[-1].y()))
            else:
                verts = list(g2d.vertices())
                if verts and len(verts) >= 2:
                    raw_pts.append(QgsPointXY(verts[0].x(), verts[0].y()))
                    raw_pts.append(QgsPointXY(verts[-1].x(), verts[-1].y()))

            # Filter out internal joints within multi-part lines
            all_verts = list(g2d.vertices())
            for pt in raw_pts:
                matches = sum(1 for v in all_verts if math.hypot(v.x() - pt.x(), v.y() - pt.y()) < 1e-4)
                if matches == 1:
                    pts.append(pt)
        except Exception as e:
            print(f"extract_all_line_endpoints exception: {e}")
        return pts

    def get_line_endpoints(self, geom):
        pts = []
        if not geom or geom.isEmpty():
            return pts
        try:
            for part in geom.constParts():
                if part and part.dimension() == 1:
                    line_geom = QgsGeometry(part.clone())
                    poly_pts = line_geom.asPolyline()
                    if poly_pts and len(poly_pts) >= 2:
                        pts.append(poly_pts[0])
                        pts.append(poly_pts[-1])
            if pts:
                return pts
        except Exception as _exc:
            _ignore_exc(_exc)

        wkb_flat = QgsWkbTypes.flatType(geom.wkbType())
        if wkb_flat == QgsWkbTypes.Type.LineString:
            try:
                poly_pts = geom.asPolyline()
                if poly_pts and len(poly_pts) >= 2:
                    pts.append(poly_pts[0])
                    pts.append(poly_pts[-1])
            except Exception as _exc:
                _ignore_exc(_exc)
        elif wkb_flat == QgsWkbTypes.Type.MultiLineString:
            try:
                for sub_line in geom.asMultiPolyline():
                    if sub_line and len(sub_line) >= 2:
                        pts.append(sub_line[0])
                        pts.append(sub_line[-1])
            except Exception as _exc:
                _ignore_exc(_exc)
        return pts

    def extract_all_points_or_lines(self, geom):
        res = []
        if not geom or geom.isEmpty():
            return res
        try:
            v_g = geom if geom.isGeosValid() else geom.makeValid()
            for part in v_g.constParts():
                g_part = QgsGeometry(part.clone())
                if g_part and not g_part.isEmpty():
                    res.append(g_part)
            if res:
                return res
        except Exception as _exc:
            _ignore_exc(_exc)
        res.append(geom)
        return res

    def is_endpoint_of_geom(self, pt_geom, line_geom, eps=1e-5):
        if not pt_geom or pt_geom.isEmpty() or not line_geom or line_geom.isEmpty():
            return False
        eps_g = pt_geom.buffer(eps, 5)
        endpoints = self.get_line_endpoints(line_geom)
        for ep in endpoints:
            if QgsGeometry.fromPointXY(ep).intersects(eps_g):
                return True
        return False

    






    @staticmethod
    def make_2d_line_geom(g):
        if not g or g.isEmpty():
            return g
        try:
            wkb_f = QgsWkbTypes.flatType(g.wkbType())
            if QgsWkbTypes.hasZ(g.wkbType()) or QgsWkbTypes.hasM(g.wkbType()):
                if wkb_f == QgsWkbTypes.Type.LineString:
                    pts = [QgsPointXY(v.x(), v.y()) for v in g.vertices()]
                    if pts and len(pts) >= 2:
                        return QgsGeometry.fromPolylineXY(pts)
                elif wkb_f == QgsWkbTypes.Type.MultiLineString:
                    lines = []
                    for part in g.constParts():
                        pts = [QgsPointXY(v.x(), v.y()) for v in part.vertices()]
                        if pts and len(pts) >= 2:
                            lines.append(pts)
                    if lines:
                        return QgsGeometry.fromMultiPolylineXY(lines)
        except Exception as _exc:
            _ignore_exc(_exc)
        return g

    def extract_all_intersection_points(self, inter_geom):
        pts = []
        if not inter_geom or inter_geom.isEmpty():
            return pts

        try:
            wkb_flat = QgsWkbTypes.flatType(inter_geom.wkbType())
            geom_type = QgsWkbTypes.geometryType(wkb_flat)

            if geom_type == QgsWkbTypes.GeometryType.PointGeometry:
                for v in inter_geom.vertices():
                    pts.append(QgsPointXY(v.x(), v.y()))
            elif wkb_flat == QgsWkbTypes.Type.GeometryCollection:
                for part in inter_geom.constParts():
                    part_geom = QgsGeometry(part.clone())
                    pts.extend(self.extract_all_intersection_points(part_geom))
            elif geom_type == QgsWkbTypes.GeometryType.LineGeometry:
                for part in inter_geom.constParts():
                    part_geom = QgsGeometry(part.clone())
                    for v in part_geom.vertices():
                        pts.append(QgsPointXY(v.x(), v.y()))
        except Exception as _exc:
            _ignore_exc(_exc)

        unique_pts = []
        seen = set()
        for p in pts:
            key = (round(p.x(), 4), round(p.y(), 4))
            if key not in seen:
                seen.add(key)
                unique_pts.append(p)

        return unique_pts








    

    def get_self_intersection_points(self, line_geom, eps=None):
        pts = []
        if not line_geom or line_geom.isEmpty():
            return pts
        try:
            wkb_f = QgsWkbTypes.flatType(line_geom.wkbType())
            coords = []
            if wkb_f == QgsWkbTypes.Type.LineString:
                coords = line_geom.asPolyline()
            elif wkb_f == QgsWkbTypes.Type.MultiLineString:
                for sub in line_geom.asMultiPolyline():
                    coords.extend(sub)

            n = len(coords)
            if n < 4:
                return pts

            if eps is None:
                crs = self.current_layer_a.crs() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid()) else None
                is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
                eps = 1e-6 if is_geo else 0.001

            is_closed = math.hypot(coords[0].x() - coords[-1].x(), coords[0].y() - coords[-1].y()) < eps

            for i in range(n - 1):
                g_seg1 = QgsGeometry.fromPolylineXY([coords[i], coords[i+1]])
                for j in range(i + 2, n - 1):
                    if is_closed and i == 0 and j == n - 2:
                        continue
                    g_seg2 = QgsGeometry.fromPolylineXY([coords[j], coords[j+1]])
                    if g_seg1.intersects(g_seg2):
                        inter = g_seg1.intersection(g_seg2)
                        if inter and not inter.isEmpty():
                            p_parts = self.extract_all_points_or_lines(inter)
                            for p_cand in p_parts:
                                if p_cand and not p_cand.isEmpty():
                                    pts.append(p_cand)
        except Exception as _exc:
            _ignore_exc(_exc)
        return pts

    def extract_all_polygons(self, geom):
        polys = []
        if not geom or geom.isEmpty():
            return polys

        v_geom = self.make_valid_polygon_geom(geom)
        if not v_geom or v_geom.isEmpty():
            return polys

        try:
            for part in v_geom.constParts():
                if part and part.dimension() == 2:
                    p_geom = QgsGeometry(part.clone())
                    if p_geom and not p_geom.isEmpty():
                        polys.append(p_geom)
            if polys:
                return polys
        except Exception as _exc:
            _ignore_exc(_exc)

        flat_type = QgsWkbTypes.flatType(v_geom.wkbType())

        if flat_type == QgsWkbTypes.Type.Polygon:
            polys.append(v_geom)
        elif flat_type == QgsWkbTypes.Type.MultiPolygon:
            try:
                mp = v_geom.asMultiPolygon()
                for poly_pts in mp:
                    p_geom = QgsGeometry.fromPolygonXY(poly_pts)
                    if p_geom and not p_geom.isEmpty():
                        polys.append(p_geom)
            except Exception as _exc:
                _ignore_exc(_exc)
        elif flat_type == QgsWkbTypes.Type.GeometryCollection:
            try:
                gc = v_geom.asGeometryCollection()
                for sub_g in gc:
                    polys.extend(self.extract_all_polygons(sub_g))
            except Exception as _exc:
                _ignore_exc(_exc)
        else:
            if QgsWkbTypes.geometryType(v_geom.wkbType()) == QgsWkbTypes.GeometryType.PolygonGeometry:
                polys.append(v_geom)

        return polys

    def get_area_m2(self, geom, layer):
        if not geom or geom.isEmpty():
            return 0.0
        try:
            if layer and hasattr(layer, 'crs') and layer.crs().isValid():
                da = QgsDistanceArea()
                da.setSourceCrs(layer.crs(), QgsProject.instance().transformContext())
                if da.willUseEllipsoid():
                    da.setEllipsoid(QgsProject.instance().ellipsoid())
                return da.measureArea(geom)
        except Exception as _exc:
            _ignore_exc(_exc)
        return geom.area()

    def extract_internal_gaps(self, feats, min_area_tol):
        """
        Deteção Sênior Exata de Lacunas Topológicas (OGC / QGIS / ArcGIS / Mapshaper):
        1. Método 1 (Nativo QGIS QgsGeometryCheckNoGaps): Extração direta de anéis interiores fechados (holes em unaryUnion).
           Captura 100% das lacunas completamente cercadas por feições contíguas (pátios internos, buracos cadastrais).
        2. Método 2 (Direct Vertex-to-Vertex Facing Engine): Extração exata de fendas abertas entre feições vizinhas (0 < d <= 2.0m),
           ligando diretamente os vértices reais enfrentados de cada estrema nas extremidades — sem buffers e sem recortes por caixa axial.
        """
        gaps = []
        if not feats or len(feats) < 2:
            return gaps

        def _extract_rings_pts(geom):
            rings = []
            if not geom or geom.isEmpty():
                return rings
            wkb_f = QgsWkbTypes.flatType(geom.wkbType())
            if wkb_f == QgsWkbTypes.Type.Polygon:
                for ring in geom.asPolygon():
                    if ring and len(ring) >= 3:
                        rings.append(ring)
            elif wkb_f == QgsWkbTypes.Type.MultiPolygon:
                for poly in geom.asMultiPolygon():
                    for ring in poly:
                        if ring and len(ring) >= 3:
                            rings.append(ring)
            return rings

        def _facing_chains(geom_src, geom_other, dist_limit):
            chains = []
            for ring in _extract_rings_pts(geom_src):
                n_pts = len(ring)
                seg_flags = []
                for i in range(n_pts - 1):
                    p_a = ring[i]
                    p_b = ring[i + 1]
                    seg_len = math.hypot(p_b.x() - p_a.x(), p_b.y() - p_a.y())
                    if seg_len <= 1e-12:
                        seg_flags.append(False)
                        continue
                    seg_geom = QgsGeometry.fromPolylineXY([p_a, p_b])
                    try:
                        d_seg = seg_geom.distance(geom_other)
                    except Exception:
                        d_seg = 999.0
                    if d_seg > dist_limit:
                        seg_flags.append(False)
                        continue
                    try:
                        pt_s = seg_geom.nearestPoint(geom_other).asPoint()
                        pt_o = geom_other.nearestPoint(QgsGeometry.fromPointXY(pt_s)).asPoint()
                        dx_n = pt_o.x() - pt_s.x()
                        dy_n = pt_o.y() - pt_s.y()
                        dist_n = math.hypot(dx_n, dy_n)
                        if dist_n <= 1e-12:
                            seg_flags.append(False)
                            continue
                        ux = (p_b.x() - p_a.x()) / seg_len
                        uy = (p_b.y() - p_a.y()) / seg_len
                        nx = dx_n / dist_n
                        ny = dy_n / dist_n
                        dot_val = abs(ux * nx + uy * ny)
                        seg_flags.append(dot_val <= 0.72)
                    except Exception:
                        seg_flags.append(False)

                # Agrupar segmentos contíguos enfrentados (considerando fecho circular do anel)
                cur_pts = []
                ring_chains = []
                for i, flag in enumerate(seg_flags):
                    if flag:
                        if not cur_pts:
                            cur_pts = [ring[i], ring[i + 1]]
                        else:
                            cur_pts.append(ring[i + 1])
                    else:
                        if cur_pts:
                            ring_chains.append(cur_pts)
                            cur_pts = []
                if cur_pts:
                    ring_chains.append(cur_pts)

                # Unir primeiro e último bloco se o anel fechar exatamente numa cadeia contínua
                if len(ring_chains) >= 2 and seg_flags and seg_flags[0] and seg_flags[-1]:
                    first_c = ring_chains[0]
                    last_c = ring_chains[-1]
                    if math.hypot(last_c[-1].x() - first_c[0].x(), last_c[-1].y() - first_c[0].y()) <= 1e-9:
                        ring_chains[0] = last_c[:-1] + first_c
                        ring_chains.pop()

                for ch in ring_chains:
                    if len(ch) >= 2:
                        chains.append(ch)
            return chains

        def _trim_chain_to_span(chain_pts, other_pts, dist_limit):
            if len(chain_pts) < 2 or len(other_pts) < 2:
                return chain_pts
            line_g = QgsGeometry.fromPolylineXY(chain_pts)
            total_len = line_g.length()
            if total_len <= 1e-12:
                return chain_pts

            # Verificar se as extremidades da cadeia já estão dentro da distância limite
            p_start = chain_pts[0]
            p_end = chain_pts[-1]
            other_g = QgsGeometry.fromPolylineXY(other_pts)
            try:
                d_start = other_g.distance(QgsGeometry.fromPointXY(p_start))
                d_end = other_g.distance(QgsGeometry.fromPointXY(p_end))
            except Exception:
                return chain_pts

            if d_start <= dist_limit * 1.15 and d_end <= dist_limit * 1.15:
                return chain_pts

            # Projetar as extremidades da cadeia oposta sobre esta cadeia para recortar excessos de segmentos longos
            t_vals = []
            for pt in (other_pts[0], other_pts[-1]):
                try:
                    t = line_g.lineLocatePoint(QgsGeometry.fromPointXY(pt))
                    if t >= 0:
                        t_vals.append(t)
                except Exception as _exc:
                    _ignore_exc(_exc)

            if len(t_vals) < 2:
                return chain_pts

            t_min = min(t_vals)
            t_max = max(t_vals)
            if t_max - t_min <= 1e-9:
                return chain_pts

            if d_start <= dist_limit * 1.15:
                t_min = 0.0
            if d_end <= dist_limit * 1.15:
                t_max = total_len

            # Construir sub-cadeia preservando os vértices reais dentro de [t_min, t_max]
            trimmed = []
            try:
                pt_a = line_g.interpolate(t_min).asPoint()
                trimmed.append(QgsPointXY(pt_a.x(), pt_a.y()))
                cum_d = 0.0
                for idx_v in range(1, len(chain_pts) - 1):
                    seg_d = math.hypot(
                        chain_pts[idx_v].x() - chain_pts[idx_v - 1].x(),
                        chain_pts[idx_v].y() - chain_pts[idx_v - 1].y(),
                    )
                    cum_d += seg_d
                    if t_min + 1e-9 < cum_d < t_max - 1e-9:
                        trimmed.append(chain_pts[idx_v])
                pt_b = line_g.interpolate(t_max).asPoint()
                trimmed.append(QgsPointXY(pt_b.x(), pt_b.y()))
            except Exception:
                return chain_pts

            return trimmed if len(trimmed) >= 2 else chain_pts

        try:
            valid_geoms = []
            for f in feats:
                g = self.make_valid_polygon_geom(f.geometry())
                if g and not g.isEmpty():
                    valid_geoms.append(g)

            if not valid_geoms or len(valid_geoms) < 2:
                return gaps

            target_layer = getattr(self, 'current_layer_a', None)
            crs = target_layer.crs() if (target_layer and hasattr(target_layer, 'crs') and target_layer.crs()) else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
            max_dist = 0.00002 if is_geo else 2.0

            union_all = QgsGeometry.unaryUnion(valid_geoms)
            if not union_all or union_all.isEmpty():
                return gaps

            seen_wkts = set()
            seen_geoms = []

            # --- MÉTODO 1: Anéis Interiores Fechados em union_all (Padrão Oficial QGIS QgsGeometryCheckNoGaps) ---
            parts = self.extract_all_polygons(union_all)
            for p in parts:
                if not p or p.isEmpty():
                    continue

                wkb_flat = QgsWkbTypes.flatType(p.wkbType())
                if wkb_flat == QgsWkbTypes.Type.Polygon:
                    try:
                        poly_pts = p.asPolygon()
                        if poly_pts and len(poly_pts) > 1:
                            for hole_pts in poly_pts[1:]:
                                h_geom = QgsGeometry.fromPolygonXY([hole_pts])
                                if h_geom and not h_geom.isEmpty():
                                    area_m2 = self.get_area_m2(h_geom, target_layer)
                                    if area_m2 >= min_area_tol:
                                        b = h_geom.boundingBox()
                                        key = f"{round(b.xMinimum(),4)}_{round(b.yMinimum(),4)}_{round(b.xMaximum(),4)}_{round(b.yMaximum(),4)}_{round(area_m2,4)}"
                                        if key not in seen_wkts:
                                            seen_wkts.add(key)
                                            seen_geoms.append(h_geom)
                                            gaps.append((h_geom, area_m2))
                    except Exception as _exc:
                        _ignore_exc(_exc)
                elif wkb_flat == QgsWkbTypes.Type.MultiPolygon:
                    try:
                        for sub_part in p.asMultiPolygon():
                            if len(sub_part) > 1:
                                for hole_pts in sub_part[1:]:
                                    h_geom = QgsGeometry.fromPolygonXY([hole_pts])
                                    if h_geom and not h_geom.isEmpty():
                                        area_m2 = self.get_area_m2(h_geom, target_layer)
                                        if area_m2 >= min_area_tol:
                                            b = h_geom.boundingBox()
                                            key = f"{round(b.xMinimum(),4)}_{round(b.yMinimum(),4)}_{round(b.xMaximum(),4)}_{round(b.yMaximum(),4)}_{round(area_m2,4)}"
                                            if key not in seen_wkts:
                                                seen_wkts.add(key)
                                                seen_geoms.append(h_geom)
                                                gaps.append((h_geom, area_m2))
                    except Exception as _exc:
                        _ignore_exc(_exc)

            # --- MÉTODO 2: Direct Vertex-to-Vertex Facing Engine (Fecho direto entre vértices das estremas) ---
            spatial_index = QgsSpatialIndex()
            feat_dict = {}
            for idx, g in enumerate(valid_geoms):
                feat_dict[idx] = g
                feat_obj = QgsFeature()
                feat_obj.setId(idx)
                feat_obj.setGeometry(g)
                spatial_index.addFeature(feat_obj)

            processed_pairs = set()
            for idx1, g1 in feat_dict.items():
                bbox1 = QgsRectangle(g1.boundingBox())
                bbox1.grow(max_dist)

                candidates = spatial_index.intersects(bbox1)
                for idx2 in candidates:
                    if idx2 <= idx1:
                        continue
                    pair_key = (idx1, idx2)
                    if pair_key in processed_pairs:
                        continue
                    processed_pairs.add(pair_key)

                    g2 = feat_dict[idx2]
                    try:
                        d = g1.distance(g2)
                    except Exception:
                        d = 999.0

                    if 0 < d <= max_dist:
                        try:
                            chains1 = _facing_chains(g1, g2, max_dist)
                            chains2 = _facing_chains(g2, g1, max_dist)
                            if not chains1 or not chains2:
                                continue

                            for c1 in chains1:
                                c1_geom = QgsGeometry.fromPolylineXY(c1)
                                best_c2 = None
                                best_d = 999.0
                                for c2 in chains2:
                                    c2_geom = QgsGeometry.fromPolylineXY(c2)
                                    d_c = c1_geom.distance(c2_geom)
                                    if d_c <= max_dist and d_c < best_d:
                                        best_d = d_c
                                        best_c2 = c2

                                if not best_c2:
                                    continue

                                pts1 = _trim_chain_to_span(c1, best_c2, max_dist)
                                pts2 = _trim_chain_to_span(best_c2, pts1, max_dist)
                                if len(pts1) < 2 or len(pts2) < 2:
                                    continue

                                # Escolher orientação sem cruzamento (fecho direto vértice-a-vértice nas extremidades)
                                d_rev = (
                                    math.hypot(pts1[-1].x() - pts2[-1].x(), pts1[-1].y() - pts2[-1].y())
                                    + math.hypot(pts2[0].x() - pts1[0].x(), pts2[0].y() - pts1[0].y())
                                )
                                d_dir = (
                                    math.hypot(pts1[-1].x() - pts2[0].x(), pts1[-1].y() - pts2[0].y())
                                    + math.hypot(pts2[-1].x() - pts1[0].x(), pts2[-1].y() - pts1[0].y())
                                )

                                if d_rev <= d_dir:
                                    ring_pts = list(pts1) + list(reversed(pts2)) + [pts1[0]]
                                else:
                                    ring_pts = list(pts1) + list(pts2) + [pts1[0]]

                                raw_gap = QgsGeometry.fromPolygonXY([ring_pts])
                                raw_gap = self.make_valid_polygon_geom(raw_gap)
                                if not raw_gap or raw_gap.isEmpty():
                                    continue

                                # Remover qualquer eventual interseção com polígonos existentes da camada
                                clean_gap = raw_gap.difference(union_all)
                                if not clean_gap or clean_gap.isEmpty():
                                    continue

                                cand_polys = self.extract_all_polygons(clean_gap)
                                for cand in cand_polys:
                                    if not cand or cand.isEmpty():
                                        continue
                                    area_m2 = self.get_area_m2(cand, target_layer)
                                    if area_m2 < min_area_tol:
                                        continue

                                    # De-duplicação espacial
                                    is_dup = False
                                    for sg in seen_geoms:
                                        if sg.intersects(cand):
                                            try:
                                                inter_s = cand.intersection(sg)
                                                if inter_s and not inter_s.isEmpty():
                                                    if (self.get_area_m2(inter_s, target_layer) / area_m2) > 0.5:
                                                        is_dup = True
                                                        break
                                            except Exception as _exc:
                                                _ignore_exc(_exc)
                                    if is_dup:
                                        continue

                                    b_cand = cand.boundingBox()
                                    key = f"{round(b_cand.xMinimum(),4)}_{round(b_cand.yMinimum(),4)}_{round(b_cand.xMaximum(),4)}_{round(b_cand.yMaximum(),4)}_{round(area_m2,4)}"
                                    if key not in seen_wkts:
                                        seen_wkts.add(key)
                                        seen_geoms.append(cand)
                                        gaps.append((cand, area_m2))
                        except Exception as _exc:
                            _ignore_exc(_exc)

        except Exception as e:
            print(f"Erro ao extrair lacunas topológicas sênior: {e}")

        return gaps


    def extract_crossing_points(self, inter_geom):
        pts = []
        if not inter_geom or inter_geom.isEmpty():
            return pts
        try:
            wkb_flat = QgsWkbTypes.flatType(inter_geom.wkbType())
            geom_type = QgsWkbTypes.geometryType(wkb_flat)

            if geom_type == QgsWkbTypes.GeometryType.PointGeometry:
                for v in inter_geom.vertices():
                    p_obj = QgsGeometry.fromPointXY(QgsPointXY(v.x(), v.y()))
                    if p_obj and not p_obj.isEmpty():
                        pts.append(p_obj)
            elif wkb_flat == QgsWkbTypes.Type.GeometryCollection:
                for part in inter_geom.constParts():
                    p_geom = QgsGeometry(part.clone())
                    if p_geom and not p_geom.isEmpty():
                        pts.extend(self.extract_crossing_points(p_geom))
        except Exception as _exc:
            _ignore_exc(_exc)
        return pts

    
    def locate_point_on_line(self, line_geom, point_or_ptxy):
        if not is_valid_qgis_obj(line_geom) or line_geom.isEmpty() or not point_or_ptxy:
            return 0.0
        try:
            px, py = self.get_xy(point_or_ptxy)
            if px is None or py is None:
                return 0.0
            p_geom = QgsGeometry.fromPointXY(QgsPointXY(px, py))
            return float(line_geom.lineLocatePoint(p_geom))
        except Exception as e:
            print(f"Error in locate_point_on_line: {e}")
            return 0.0
    def merge_lines_safe(self, geom):
        if not is_valid_qgis_obj(geom) or geom.isEmpty():
            return geom
        try:
            if hasattr(geom, "mergeLines"):
                res = geom.mergeLines()
                if is_valid_qgis_obj(res) and not res.isEmpty():
                    return res
        except Exception as e:
            print(f"mergeLines exception: {e}")

        try:
            if hasattr(geom, "lineMerge"):
                res = geom.lineMerge()
                if is_valid_qgis_obj(res) and not res.isEmpty():
                    return res
        except Exception as e:
            print(f"lineMerge exception: {e}")

        try:
            wkb_f = QgsWkbTypes.flatType(geom.wkbType())
            if wkb_f == QgsWkbTypes.Type.MultiLineString:
                parts = geom.asMultiPolyline()
                if len(parts) >= 2:
                    merged_pts = list(parts[0])
                    for p in parts[1:]:
                        if not p:
                            continue
                        p0 = merged_pts[0]
                        pn = merged_pts[-1]
                        q0 = p[0]
                        qn = p[-1]
                        if math.hypot(pn.x() - q0.x(), pn.y() - q0.y()) < 1e-4:
                            merged_pts.extend(p[1:])
                        elif math.hypot(pn.x() - qn.x(), pn.y() - qn.y()) < 1e-4:
                            merged_pts.extend(reversed(p[:-1]))
                        elif math.hypot(p0.x() - qn.x(), p0.y() - qn.y()) < 1e-4:
                            merged_pts = list(p) + merged_pts[1:]
                        elif math.hypot(p0.x() - q0.x(), p0.y() - q0.y()) < 1e-4:
                            merged_pts = list(reversed(p)) + merged_pts[1:]
                        else:
                            merged_pts.extend(p)
                    res = QgsGeometry.fromPolylineXY(merged_pts)
                    if is_valid_qgis_obj(res) and not res.isEmpty():
                        return res
        except Exception as e:
            print(f"Fallback merge exception: {e}")

        return geom

    
    def line_has_vertex_at_point(self, line_geom, pt_input, eps=None):
        if not line_geom or line_geom.isEmpty() or pt_input is None:
            return False

        if eps is None:
            crs = self.current_layer_a.crs() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid()) else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
            eps = 1e-5 if is_geo else 0.005

        px, py = None, None
        if hasattr(pt_input, 'x') and hasattr(pt_input, 'y'):
            try:
                px, py = pt_input.x(), pt_input.y()
            except Exception as _exc:
                _ignore_exc(_exc)
        elif isinstance(pt_input, (tuple, list)) and len(pt_input) >= 2:
            px, py = float(pt_input[0]), float(pt_input[1])
        elif hasattr(pt_input, 'vertices'):
            try:
                for v in pt_input.vertices():
                    px, py = v.x(), v.y()
                    break
            except Exception as _exc:
                _ignore_exc(_exc)

        if px is None or py is None:
            return False

        eps_sq = eps * eps
        try:
            for v in line_geom.vertices():
                dx = v.x() - px
                dy = v.y() - py
                if (dx * dx + dy * dy) <= eps_sq:
                    return True
        except Exception as _exc:
            _ignore_exc(_exc)

        return False

    def check_line_redundant_vertices_senior(self, g2d, fid, other_nodes_dict, eps=0.001):
        if not g2d or g2d.isEmpty():
            return False

        eps_sq = eps * eps
        parts = []
        try:
            if g2d.isMultipart():
                parts = g2d.asMultiPolyline()
            else:
                parts = [g2d.asPolyline()]
        except Exception:
            return False

        for polyline in parts:
            if not polyline or len(polyline) <= 2:
                continue

            coords = [(pt.x(), pt.y()) for pt in polyline]
            for i in range(1, len(coords) - 1):
                p_prev = coords[i-1]
                p_curr = coords[i]
                p_next = coords[i+1]

                key = (round(p_curr[0], 4), round(p_curr[1], 4))
                fids_at_node = other_nodes_dict.get(key, set())
                if len(fids_at_node - {fid}) > 0:
                    continue

                x1, y1 = p_prev
                x2, y2 = p_curr
                x3, y3 = p_next
                dx = x3 - x1
                dy = y3 - y1
                seg_len_sq = dx*dx + dy*dy
                if seg_len_sq < 1e-12:
                    return True

                t = max(0.0, min(1.0, ((x2 - x1)*dx + (y2 - y1)*dy) / seg_len_sq))
                proj_x = x1 + t * dx
                proj_y = y1 + t * dy
                dist_sq = (x2 - proj_x)**2 + (y2 - proj_y)**2

                if dist_sq <= eps_sq:
                    return True

        return False

    def clean_and_purify_line_senior(self, g2d, fid, other_nodes_dict, eps=0.001):
        if not g2d or g2d.isEmpty():
            return g2d

        eps_sq = eps * eps
        parts = []
        try:
            if g2d.isMultipart():
                parts = g2d.asMultiPolyline()
            else:
                parts = [g2d.asPolyline()]
        except Exception:
            return g2d

        cleaned_parts = []
        modified = False

        for polyline in parts:
            if not polyline or len(polyline) <= 2:
                cleaned_parts.append(polyline)
                continue

            coords = [(pt.x(), pt.y()) for pt in polyline]
            cleaned = [coords[0]]

            for i in range(1, len(coords) - 1):
                p_prev = cleaned[-1]
                p_curr = coords[i]
                p_next = coords[i+1]

                key = (round(p_curr[0], 4), round(p_curr[1], 4))
                fids_at_node = other_nodes_dict.get(key, set())
                if len(fids_at_node - {fid}) > 0:
                    cleaned.append(p_curr)
                    continue

                x1, y1 = p_prev
                x2, y2 = p_curr
                x3, y3 = p_next
                dx = x3 - x1
                dy = y3 - y1
                seg_len_sq = dx*dx + dy*dy
                if seg_len_sq < 1e-12:
                    modified = True
                    continue

                t = max(0.0, min(1.0, ((x2 - x1)*dx + (y2 - y1)*dy) / seg_len_sq))
                proj_x = x1 + t * dx
                proj_y = y1 + t * dy
                dist_sq = (x2 - proj_x)**2 + (y2 - proj_y)**2

                if dist_sq > eps_sq:
                    cleaned.append(p_curr)
                else:
                    modified = True

            cleaned.append(coords[-1])
            cleaned_parts.append(cleaned)

        if not modified:
            return g2d

        try:
            if g2d.isMultipart():
                new_lines = [[QgsPointXY(pt[0], pt[1]) for pt in part] for part in cleaned_parts]
                return QgsGeometry.fromMultiPolylineXY(new_lines)
            else:
                new_pts = [QgsPointXY(pt[0], pt[1]) for pt in cleaned_parts[0]]
                return QgsGeometry.fromPolylineXY(new_pts)
        except Exception:
            return g2d

    def clean_and_purify_polygon_vertices(self, geom, layer=None, eps=None):
        """
        Removes duplicate and collinear redundant vertices from Polygon/MultiPolygon
        rings without dropping small polygons or interior holes, and preserves multipart type.
        """
        if not geom or geom.isEmpty():
            return geom

        crs = None
        try:
            if layer and hasattr(layer, 'crs') and layer.crs() and layer.crs().isValid():
                crs = layer.crs()
            elif hasattr(self, 'current_layer_a') and self.current_layer_a and hasattr(self.current_layer_a, 'crs'):
                crs = self.current_layer_a.crs()
        except Exception:
            crs = None

        is_geo = bool(crs and hasattr(crs, 'isGeographic') and crs.isGeographic())
        if eps is None:
            eps = 1e-5 if is_geo else 0.001
        eps_sq = eps * eps
        eps_dup = 1e-8 if is_geo else 1e-5
        eps_simp = 1e-7 if is_geo else 0.001

        is_multi = False
        try:
            if geom.isMultipart() or (layer and hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType())):
                is_multi = True
        except Exception as _exc:
            _ignore_exc(_exc)

        poly_list = []
        try:
            if geom.isMultipart():
                poly_list = geom.asMultiPolygon()
            else:
                p = geom.asPolygon()
                if p:
                    poly_list = [p]
        except Exception:
            poly_list = []

        if not poly_list:
            try:
                for part in geom.constParts():
                    if part and part.dimension() == 2:
                        pg = QgsGeometry(part.clone())
                        p = pg.asPolygon()
                        if p:
                            poly_list.append(p)
            except Exception as _exc:
                _ignore_exc(_exc)

        if not poly_list:
            return geom

        cleaned_polys = []
        modified = False

        for poly in poly_list:
            cleaned_rings = []
            for ring in poly:
                if not ring or len(ring) < 4:
                    cleaned_rings.append([(pt.x(), pt.y()) for pt in ring] if ring else [])
                    continue

                raw_coords = [(pt.x(), pt.y()) for pt in ring]
                # Remove consecutive duplicate vertices (except closing vertex handled below)
                dedup = [raw_coords[0]]
                for pt in raw_coords[1:-1]:
                    if math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > eps_dup:
                        dedup.append(pt)
                    else:
                        modified = True

                # Ensure closed ring
                if math.hypot(dedup[-1][0] - dedup[0][0], dedup[-1][1] - dedup[0][1]) <= eps_dup and len(dedup) > 3:
                    dedup.pop()
                    modified = True
                dedup.append(dedup[0])

                if len(dedup) <= 4:
                    cleaned_rings.append(dedup)
                    continue

                kept = [dedup[0]]
                for i in range(1, len(dedup) - 1):
                    p_prev = kept[-1]
                    p_curr = dedup[i]
                    p_next = dedup[i + 1]

                    x1, y1 = p_prev
                    x2, y2 = p_curr
                    x3, y3 = p_next
                    dx = x3 - x1
                    dy = y3 - y1
                    seg_len_sq = dx * dx + dy * dy
                    if seg_len_sq < 1e-12:
                        modified = True
                        continue

                    t = max(0.0, min(1.0, ((x2 - x1) * dx + (y2 - y1) * dy) / seg_len_sq))
                    proj_x = x1 + t * dx
                    proj_y = y1 + t * dy
                    dist_sq = (x2 - proj_x) ** 2 + (y2 - proj_y) ** 2

                    if dist_sq > eps_sq or len(kept) + (len(dedup) - 1 - i) <= 3:
                        kept.append(p_curr)
                    else:
                        modified = True

                # Check if closing vertex (kept[0]) itself is collinear between kept[-1] and kept[1]
                if len(kept) >= 4:
                    x1, y1 = kept[-1]
                    x2, y2 = kept[0]
                    x3, y3 = kept[1]
                    dx = x3 - x1
                    dy = y3 - y1
                    seg_len_sq = dx * dx + dy * dy
                    if seg_len_sq >= 1e-12:
                        t = max(0.0, min(1.0, ((x2 - x1) * dx + (y2 - y1) * dy) / seg_len_sq))
                        proj_x = x1 + t * dx
                        proj_y = y1 + t * dy
                        if (x2 - proj_x) ** 2 + (y2 - proj_y) ** 2 <= eps_sq:
                            kept.pop(0)
                            modified = True

                kept.append(kept[0])
                if len(kept) >= 4:
                    cleaned_rings.append(kept)
                else:
                    cleaned_rings.append(raw_coords)

            if cleaned_rings and cleaned_rings[0] and len(cleaned_rings[0]) >= 4:
                cleaned_polys.append(cleaned_rings)

        if not cleaned_polys:
            return geom

        try:
            if is_multi:
                mp_pts = [[[QgsPointXY(pt[0], pt[1]) for pt in r] for r in poly] for poly in cleaned_polys]
                new_g = QgsGeometry.fromMultiPolygonXY(mp_pts)
            else:
                p_pts = [[QgsPointXY(pt[0], pt[1]) for pt in r] for r in cleaned_polys[0]]
                new_g = QgsGeometry.fromPolygonXY(p_pts)

            if new_g and not new_g.isEmpty() and new_g.isGeosValid():
                if not modified:
                    # Fallback simplify in case QGIS WKT has extra collinear/duplicate precision noise
                    try:
                        g_cp = QgsGeometry(new_g)
                        g_cp.removeDuplicateNodes(eps_dup)
                        g_s = g_cp.simplify(eps_simp)
                        if g_s and not g_s.isEmpty() and g_s.isGeosValid():
                            if is_multi and not g_s.isMultipart():
                                g_s.convertToMultiType()
                            return g_s
                    except Exception as _exc:
                        _ignore_exc(_exc)
                return new_g
        except Exception as _exc:
            _ignore_exc(_exc)

        # Safe fallback using native simplify without dropping holes or small polygons
        try:
            g_fb = QgsGeometry(geom)
            g_fb.removeDuplicateNodes(eps_dup)
            g_simp = g_fb.simplify(eps_simp)
            if g_simp and not g_simp.isEmpty() and g_simp.isGeosValid():
                if is_multi and not g_simp.isMultipart():
                    g_simp.convertToMultiType()
                return g_simp
        except Exception as _exc:
            _ignore_exc(_exc)

        return geom


    
    def classify_feature_vertices(self, geom, fid=None, other_nodes_dict=None, eps=None):
        if not geom or geom.isEmpty():
            return [], []

        if eps is None:
            crs = self.current_layer_a.crs() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid()) else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
            eps = 1e-5 if is_geo else 0.001

        eps_sq = eps * eps
        if other_nodes_dict is None:
            other_nodes_dict = getattr(self, 'node_to_fids', {})

        g2d = self.make_2d_line_geom(geom) if hasattr(self, 'make_2d_line_geom') else geom
        if not g2d or g2d.isEmpty():
            g2d = geom

        lines_or_rings = []
        try:
            wkb_flat = QgsWkbTypes.flatType(g2d.wkbType())
            geom_type = QgsWkbTypes.geometryType(wkb_flat)

            if geom_type == QgsWkbTypes.GeometryType.PolygonGeometry:
                for poly_part in g2d.constParts():
                    p_geom = QgsGeometry(poly_part.clone())
                    try:
                        p_poly = p_geom.asPolygon()
                        for ring in p_poly:
                            if ring:
                                lines_or_rings.append([(v.x(), v.y()) for v in ring])
                    except Exception:
                        verts = list(p_geom.vertices())
                        if verts:
                            lines_or_rings.append([(v.x(), v.y()) for v in verts])
            else:
                if g2d.isMultipart():
                    for part in g2d.constParts():
                        p_geom = QgsGeometry(part.clone())
                        verts = list(p_geom.vertices())
                        if verts:
                            lines_or_rings.append([(v.x(), v.y()) for v in verts])
                else:
                    verts = list(g2d.vertices())
                    if verts:
                        lines_or_rings.append([(v.x(), v.y()) for v in verts])
        except Exception:
            verts = list(geom.vertices())
            if verts:
                lines_or_rings.append([(v.x(), v.y()) for v in verts])

        redundant = []
        non_redundant = []

        for coords in lines_or_rings:
            if len(coords) <= 2:
                non_redundant.extend(coords)
                continue

            is_closed = (coords[0] == coords[-1])
            if is_closed and len(coords) > 3:
                kept = [coords[0]]
                non_redundant.append(coords[0])

                for i in range(1, len(coords) - 1):
                    p_prev = kept[-1]
                    p_curr = coords[i]
                    p_next = coords[i+1]

                    key = (round(p_curr[0], 4), round(p_curr[1], 4))
                    fids_at_node = other_nodes_dict.get(key, set())
                    if fid is not None and len(fids_at_node - {fid}) > 0:
                        kept.append(p_curr)
                        non_redundant.append(p_curr)
                        continue

                    x1, y1 = p_prev
                    x2, y2 = p_curr
                    x3, y3 = p_next
                    dx = x3 - x1
                    dy = y3 - y1
                    seg_len_sq = dx*dx + dy*dy
                    if seg_len_sq < 1e-12:
                        redundant.append(p_curr)
                        continue

                    t = max(0.0, min(1.0, ((x2 - x1)*dx + (y2 - y1)*dy) / seg_len_sq))
                    proj_x = x1 + t * dx
                    proj_y = y1 + t * dy
                    dist_sq = (x2 - proj_x)**2 + (y2 - proj_y)**2

                    if dist_sq <= eps_sq:
                        redundant.append(p_curr)
                    else:
                        kept.append(p_curr)
                        non_redundant.append(p_curr)

                non_redundant.append(coords[-1])
            else:
                non_redundant.append(coords[0])
                kept_prev = coords[0]

                for i in range(1, len(coords) - 1):
                    p_prev = kept_prev
                    p_curr = coords[i]
                    p_next = coords[i+1]

                    key = (round(p_curr[0], 4), round(p_curr[1], 4))
                    fids_at_node = other_nodes_dict.get(key, set())
                    if fid is not None and len(fids_at_node - {fid}) > 0:
                        kept_prev = p_curr
                        non_redundant.append(p_curr)
                        continue

                    x1, y1 = p_prev
                    x2, y2 = p_curr
                    x3, y3 = p_next
                    dx = x3 - x1
                    dy = y3 - y1
                    seg_len_sq = dx*dx + dy*dy
                    if seg_len_sq < 1e-12:
                        redundant.append(p_curr)
                        continue

                    t = max(0.0, min(1.0, ((x2 - x1)*dx + (y2 - y1)*dy) / seg_len_sq))
                    proj_x = x1 + t * dx
                    proj_y = y1 + t * dy
                    dist_sq = (x2 - proj_x)**2 + (y2 - proj_y)**2

                    if dist_sq <= eps_sq:
                        redundant.append(p_curr)
                    else:
                        kept_prev = p_curr
                        non_redundant.append(p_curr)

                non_redundant.append(coords[-1])

        return redundant, non_redundant


    def audit_line_topology(self, clear_errors=True):
        if clear_errors:
            self.all_errors = []
            self.clear_all_rubber_bands()

        if not self.current_layer_a or not self.current_layer_a.isValid():
            return

        min_len_tol = self.spin_min_area.value() if hasattr(self, 'spin_min_area') else 0.01
        if not is_valid_qgis_obj(getattr(self, 'current_layer_b', None)):
            self.current_layer_b = None

        feats_a = list(self.current_layer_a.getFeatures())
        n_a = len(feats_a)

        # Map vertex coordinates to feature IDs for intersection node protection
        node_to_fids = {}
        for f_node in feats_a:
            raw_g_node = f_node.geometry()
            if raw_g_node and not raw_g_node.isEmpty():
                g2d_node = self.make_2d_line_geom(raw_g_node)
                if g2d_node and not g2d_node.isEmpty():
                    for v_n in g2d_node.vertices():
                        k_n = (round(v_n.x(), 4), round(v_n.y(), 4))
                        if k_n not in node_to_fids:
                            node_to_fids[k_n] = set()
                        node_to_fids[k_n].add(f_node.id())
        self.node_to_fids = node_to_fids
        self.connect_layer_selection_signal(self.current_layer_a)
        self.lbl_status.setText(f"Auditing lines in {self.current_layer_a.name()} ({n_a} features)...")

        crs_line = self.current_layer_a.crs() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid()) else None
        is_geo_line = crs_line and hasattr(crs_line, 'isGeographic') and crs_line.isGeographic()
        eps_tol = 1e-5 if is_geo_line else 0.001
        grow_dist = 0.01 if is_geo_line else 10.0

        # 1. Geometria Inválida, Multi-partes, Auto-interseção e Vértices Redundantes na Camada A
        feat_dict_a = {}
        valid_line_geoms_a = []
        spatial_index_a = QgsSpatialIndex()

        for f in feats_a:
            raw_g = f.geometry()
            if not raw_g or raw_g.isEmpty():
                continue

            g2d = self.make_2d_line_geom(raw_g)

            # i. Geometria Inválida
            if not g2d.isGeosValid():
                len_m = g2d.length()
                self.all_errors.append({
                    'id': len(self.all_errors) + 1,
                    'type': 'Invalid Geometry (OGC)',
                    'geom': g2d,
                    'area': len_m,
                    'layer_a': self.current_layer_a,
                    'f1_id': f.id(),
                    'f1_area': len_m,
                    'layer_b': None,
                    'f2_id': None,
                    'status': self.check_err_status('Invalid Geometry (OGC)', f.id(), None)
                })

            # ii. MultiLineString (1 error per individual part so user can isolate specific parts)
            wkb_flat = QgsWkbTypes.flatType(g2d.wkbType())
            if wkb_flat == QgsWkbTypes.Type.MultiLineString:
                try:
                    part_geoms = self.extract_singlepart_geometries(g2d)
                    if len(part_geoms) > 1:
                        total_parts = len(part_geoms)
                        for p_idx, p_geom in enumerate(part_geoms):
                            p_len = p_geom.length()
                            self.all_errors.append({
                                'id': len(self.all_errors) + 1,
                                'type': 'Multi-Part Feature (MultiLineString)',
                                'geom': p_geom,
                                'area': p_len,
                                'layer_a': self.current_layer_a,
                                'f1_id': f.id(),
                                'f1_area': p_len,
                                'part_idx': p_idx,
                                'total_parts': total_parts,
                                'layer_b': None,
                                'f2_id': None,
                                'status': self.check_err_status('Multi-Part Feature (MultiLineString)', f.id(), None, p_geom, self.current_layer_a)
                            })
                except Exception as _exc:
                    _ignore_exc(_exc)

            # iii. Auto-interseção / Laço de Linha
            if g2d.isGeosValid() and not g2d.isSimple():
                len_m = g2d.length()
                self_pts = self.get_self_intersection_points(g2d)
                if self_pts:
                    for sp_geom in self_pts:
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Auto-interseção / Laço de Linha',
                            'geom': sp_geom,
                            'area': len_m,
                            'layer_a': self.current_layer_a,
                            'f1_id': f.id(),
                            'f1_area': len_m,
                            'layer_b': None,
                            'f2_id': None,
                            'status': self.check_err_status('Auto-interseção / Laço de Linha', f.id(), None)
                        })
                else:
                    self.all_errors.append({
                        'id': len(self.all_errors) + 1,
                        'type': 'Auto-interseção / Laço de Linha',
                        'geom': g2d,
                        'area': len_m,
                        'layer_a': self.current_layer_a,
                        'f1_id': f.id(),
                        'f1_area': len_m,
                        'layer_b': None,
                        'f2_id': None,
                        'status': self.check_err_status('Auto-interseção / Laço de Linha', f.id(), None)
                    })

            # iv. Vértices Redundantes / Colineares (Protegendo nós de interseção topológicos)
            if g2d.isGeosValid():
                try:
                    eps_simp = 1e-7 if is_geo_line else 0.001
                    if self.check_line_redundant_vertices_senior(g2d, f.id(), node_to_fids, eps=eps_simp):
                        len_m = g2d.length()
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Redundant / Collinear Vertices',
                            'geom': g2d,
                            'area': len_m,
                            'layer_a': self.current_layer_a,
                            'f1_id': f.id(),
                            'f1_area': len_m,
                            'layer_b': None,
                            'f2_id': None,
                            'status': self.check_err_status('Redundant / Collinear Vertices', f.id(), None)
                        })
                except Exception as _exc:
                    _ignore_exc(_exc)

            # Store for spatial index and line-line intersection tests
            v_feat = QgsFeature(f)
            v_feat.setGeometry(g2d)
            feat_dict_a[f.id()] = (v_feat, g2d)
            spatial_index_a.addFeature(v_feat)
            valid_line_geoms_a.append((f.id(), g2d))

        # --- 2. Interseções Intra-Camada A (Detecção Exata de Cruzamentos sem Nó) ---
        processed_pairs = set()
        for f1_id, (f1_v, g1) in feat_dict_a.items():
            bbox_query = QgsRectangle(g1.boundingBox())
            bbox_query.grow(grow_dist)

            candidates = spatial_index_a.intersects(bbox_query)
            for f2_id in candidates:
                if f1_id == f2_id:
                    continue
                
                pair_key = tuple(sorted([int(f1_id), int(f2_id)]))
                if pair_key in processed_pairs:
                    continue
                processed_pairs.add(pair_key)

                if f2_id not in feat_dict_a:
                    continue
                f2_v, g2 = feat_dict_a[f2_id]

                if g1.intersects(g2):
                    try:
                        # Linha Duplicada
                        if g1.equals(g2):
                            len_m = g1.length()
                            self.all_errors.append({
                                'id': len(self.all_errors) + 1,
                                'type': 'Duplicate Line',
                                'geom': g1,
                                'area': len_m,
                                'layer_a': self.current_layer_a,
                                'f1_id': f1_id,
                                'f1_area': len_m,
                                'layer_b': self.current_layer_a,
                                'f2_id': f2_id,
                                'f2_area': g2.length(),
                                'status': self.check_err_status('Duplicate Line', f1_id, f2_id)
                            })
                            continue

                        # Cruzamento sem Nó
                        inter = g1.intersection(g2)
                        if inter and not inter.isEmpty():
                            cross_pts = self.extract_all_intersection_points(inter)
                            for pt_xy in cross_pts:
                                v1 = self.line_has_vertex_at_point(g1, pt_xy, eps_tol)
                                v2 = self.line_has_vertex_at_point(g2, pt_xy, eps_tol)
                                if not (v1 and v2):
                                    pt_geom = QgsGeometry.fromPointXY(pt_xy)
                                    self.all_errors.append({
                                        'id': len(self.all_errors) + 1,
                                        'type': 'Line Crossing Without Node',
                                        'geom': pt_geom,
                                        'area': 0.0,
                                        'layer_a': self.current_layer_a,
                                        'f1_id': f1_id,
                                        'f1_area': g1.length(),
                                        'layer_b': self.current_layer_a,
                                        'f2_id': f2_id,
                                        'f2_area': g2.length(),
                                        'status': self.check_err_status('Line Crossing Without Node', f1_id, f2_id)
                                    })
                    except Exception as _exc:
                        _ignore_exc(_exc)

        # --- 3. Interseções Inter-Camadas (Camada A vs Camada B) ---
        layer_b_active = self.current_layer_b if (self.current_layer_b and self.current_layer_b.isValid()) else None
        if layer_b_active:
            feats_b = list(layer_b_active.getFeatures())
            spatial_index_b = QgsSpatialIndex()
            feat_dict_b = {}
            for f in feats_b:
                g = f.geometry()
                if g and not g.isEmpty():
                    g2d_b = self.make_2d_line_geom(g)
                    v_feat = QgsFeature(f)
                    v_feat.setGeometry(g2d_b)
                    feat_dict_b[f.id()] = (v_feat, g2d_b)
                    spatial_index_b.addFeature(v_feat)

            for f1_id, (f1_v, g1) in feat_dict_a.items():
                bbox_query = QgsRectangle(g1.boundingBox())
                bbox_query.grow(grow_dist)

                candidates_b = spatial_index_b.intersects(bbox_query)
                for f2_id in candidates_b:
                    if f2_id not in feat_dict_b:
                        continue
                    f2_v, g2 = feat_dict_b[f2_id]

                    if g1.intersects(g2):
                        try:
                            inter = g1.intersection(g2)
                            if inter and not inter.isEmpty():
                                cross_pts = self.extract_all_intersection_points(inter)
                                for pt_xy in cross_pts:
                                    v1 = self.line_has_vertex_at_point(g1, pt_xy, eps_tol)
                                    v2 = self.line_has_vertex_at_point(g2, pt_xy, eps_tol)
                                    if not (v1 and v2):
                                        pt_geom = QgsGeometry.fromPointXY(pt_xy)
                                        self.all_errors.append({
                                            'id': len(self.all_errors) + 1,
                                            'type': 'Line Crossing Without Node (Inter-Layer)',
                                            'geom': pt_geom,
                                            'area': 0.0,
                                            'layer_a': self.current_layer_a,
                                            'f1_id': f1_id,
                                            'f1_area': g1.length(),
                                            'layer_b': layer_b_active,
                                            'f2_id': f2_id,
                                            'f2_area': g2.length(),
                                            'status': self.check_err_status('Line Crossing Without Node (Inter-Layer)', f1_id, f2_id)
                                        })
                        except Exception as _exc:
                            _ignore_exc(_exc)

                # --- 4. Dangles & Pseudo-Nós na Camada A (Rigorous Topological Engine v86) ---
        endpoint_map = {}
        seen_dangle_keys = set()
        eps_node = 1e-5 if is_geo_line else 0.0001  # Strict 0.1 mm tolerance for exact topological node matching

        for fid, g in valid_line_geoms_a:
            try:
                pts = self.extract_all_line_endpoints(g)
                for pt_xy in pts:
                    pt_key = (round(pt_xy.x(), 6 if is_geo_line else 4), round(pt_xy.y(), 6 if is_geo_line else 4))
                    if pt_key not in endpoint_map:
                        endpoint_map[pt_key] = []
                    endpoint_map[pt_key].append((fid, pt_xy, g))

                    bbox_pt = QgsRectangle(pt_xy.x() - grow_dist, pt_xy.y() - grow_dist, pt_xy.x() + grow_dist, pt_xy.y() + grow_dist)
                    candidate_fids = spatial_index_a.intersects(bbox_pt)

                    valid_vertex_connections = 0

                    # 1. Check connections within Layer A
                    for other_fid in candidate_fids:
                        if int(other_fid) == int(fid):
                            # Check if endpoint pt_xy connects to OTHER vertices in the SAME feature g (loops or multi-part joins)
                            try:
                                v_matches = 0
                                for v_item in g.vertices():
                                    if math.hypot(v_item.x() - pt_xy.x(), v_item.y() - pt_xy.y()) <= eps_node:
                                        v_matches += 1
                                if v_matches > 1:
                                    valid_vertex_connections += 1
                            except Exception as _exc:
                                _ignore_exc(_exc)
                            continue
                        if other_fid not in feat_dict_a:
                            continue
                        other_v, other_g = feat_dict_a[other_fid]

                        if self.line_has_vertex_at_point(other_g, pt_xy, eps=eps_node):
                            if not self.is_duplicate_at_pt(g, other_g, pt_xy, eps=eps_tol):
                                valid_vertex_connections += 1

                    # 2. Check connections with Layer B if active
                    if valid_vertex_connections == 0 and layer_b_active:
                        candidate_fids_b = spatial_index_b.intersects(bbox_pt) if 'spatial_index_b' in locals() else []
                        for other_fid_b in candidate_fids_b:
                            if other_fid_b not in feat_dict_b:
                                continue
                            other_v_b, other_g_b = feat_dict_b[other_fid_b]
                            if self.line_has_vertex_at_point(other_g_b, pt_xy, eps=eps_node):
                                valid_vertex_connections += 1

                    if valid_vertex_connections == 0:
                        # Check if line g is a genuine closed ring (start == end)
                        is_closed_ring = False
                        wkb_f = QgsWkbTypes.flatType(g.wkbType())
                        if wkb_f == QgsWkbTypes.Type.LineString:
                            v_list = list(g.vertices())
                            if len(v_list) >= 4 and math.hypot(v_list[0].x() - v_list[-1].x(), v_list[0].y() - v_list[-1].y()) < 1e-6:
                                is_closed_ring = True

                        if not is_closed_ring:
                            dangle_key = (int(fid), round(pt_xy.x(), 6 if is_geo_line else 4), round(pt_xy.y(), 6 if is_geo_line else 4))
                            if dangle_key not in seen_dangle_keys:
                                seen_dangle_keys.add(dangle_key)
                                geom_pt = QgsGeometry.fromPointXY(pt_xy)
                                self.all_errors.append({
                                    'id': len(self.all_errors) + 1,
                                    'type': 'Dangle',
                                    'geom': geom_pt,
                                    'area': 0.0,
                                    'layer_a': self.current_layer_a,
                                    'f1_id': fid,
                                    'f1_area': g.length(),
                                    'layer_b': None,
                                    'f2_id': None,
                                    'status': self.check_err_status('Dangle', fid, None)
                                })
            except Exception as _exc:
                _ignore_exc(_exc)

        # 5. Pseudo-Nós
        for pt_key, touches in endpoint_map.items():
            non_dup_touches = []
            for fid, pt_xy, g in touches:
                is_dup = False
                for prev_fid, prev_pt, prev_g in non_dup_touches:
                    if self.is_duplicate_at_pt(g, prev_g, pt_xy, eps_tol):
                        is_dup = True
                        break
                if not is_dup:
                    non_dup_touches.append((fid, pt_xy, g))

            if len(non_dup_touches) == 2:
                fid1, pt1, g1 = non_dup_touches[0]
                fid2, pt2, g2 = non_dup_touches[1]
                geom_pt = QgsGeometry.fromPointXY(pt1)

                touches_other = False
                bbox_pn = QgsRectangle(pt1.x() - grow_dist, pt1.y() - grow_dist, pt1.x() + grow_dist, pt1.y() + grow_dist)
                candidate_fids = spatial_index_a.intersects(bbox_pn)

                for other_fid in candidate_fids:
                    if int(other_fid) in (int(fid1), int(fid2)):
                        continue
                    if other_fid not in feat_dict_a:
                        continue
                    other_v, other_g = feat_dict_a[other_fid]

                    if self.line_has_vertex_at_point(other_g, pt1, eps=eps_node):
                        if not self.is_duplicate_at_pt(g1, other_g, pt1, eps_tol) and not self.is_duplicate_at_pt(g2, other_g, pt1, eps_tol):
                            touches_other = True
                            break

                if not touches_other:
                    self.all_errors.append({
                        'id': len(self.all_errors) + 1,
                        'type': 'Pseudo-Node',
                        'geom': geom_pt,
                        'area': 0.0,
                        'layer_a': self.current_layer_a,
                        'f1_id': fid1,
                        'f1_area': g1.length(),
                        'layer_b': self.current_layer_a,
                        'f2_id': fid2,
                        'f2_area': g2.length(),
                        'status': self.check_err_status('Pseudo-Node', fid1, fid2)
                    })

        self.apply_error_filter()


    def audit_topology(self, validate_extent=False):
        if not hasattr(self, 'current_layer_a') or not is_valid_qgis_obj(self.current_layer_a):
            if hasattr(self, 'combo_layer_a') and self.combo_layer_a and self.combo_layer_a.count() > 0:
                lyr_id = self.combo_layer_a.currentData()
                if lyr_id:
                    try:
                        self.current_layer_a = QgsProject.instance().mapLayer(lyr_id)
                    except Exception:
                        self.current_layer_a = None

        if not is_valid_qgis_obj(getattr(self, 'current_layer_a', None)):
            QMessageBox.warning(self, "Warning", "Please select a valid vector layer before running the audit.")
            if hasattr(self, 'lbl_status'):
                self.lbl_status.setText("⚠️ Audit cancelled: No valid vector layer selected.")
            return

        self.all_errors = []
        self.clear_all_rubber_bands()

        # Parte 1 - Carregar regras topológicas do projeto QGIS
        rules = TopologyRulesDialog.get_project_rules()

        # PARTE 2: RESTRIÇÃO ESTRITA - Sem a definição prévia de regras, a auditoria NÃO PODE ser executada!
        if not rules or len(rules) == 0:
            reply = QMessageBox.warning(
                self,
                "Audit Blocked (Step 1 Required)",
                "⚠️ No topology rules defined.\n\n"
                "De acordo com a especificação do sistema:\n"
                "• Parte 1: Definir as regras topológicas no Gestor de Regras.\n"
                "• Parte 2: Executar auditoria com base nas regras previamente definidas.\n\n"
                "Sem a definição prévia de regras na Parte 1, a auditoria não pode ser executada.\n\n"
                "Would you like to open the Topology Rules Manager now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.open_rules_dialog()
            self.lbl_status.setText("⚠️ Audit blocked: No rules defined in Step 1.")
            return

        # Parte 3 - Atualizar o filtro de categorias de erro com APENAS as regras configuradas na Parte 1
        self.update_error_filter_combo(rules)

        self.lbl_status.setText(f"Running audit based on {len(rules)} Step 1 defined rules...")

        # Executar a auditoria baseada ESTRITAMENTE nas regras ativas previamente definidas
        for r in rules:
            lyr_a_id = r.get('layer_a_id')
            lyr_a = QgsProject.instance().mapLayer(lyr_a_id) if lyr_a_id else None
            if not lyr_a or not isinstance(lyr_a, QgsVectorLayer) or not lyr_a.isValid():
                continue

            self.current_layer_a = lyr_a
            rule_type = r.get('rule_type', '')
            lyr_b_id = r.get('layer_b_id')
            lyr_b = QgsProject.instance().mapLayer(lyr_b_id) if lyr_b_id else None
            self.current_layer_b = lyr_b

            if self.is_line_layer(lyr_a):
                self.audit_line_topology_for_rule(rule_type, lyr_a, lyr_b, validate_extent)
            elif self.is_point_layer(lyr_a):
                self.audit_point_topology_for_rule(rule_type, lyr_a, lyr_b, validate_extent)
            else:
                self.audit_polygon_topology_for_rule(rule_type, lyr_a, lyr_b, validate_extent)

        # Strict enforcement: ONLY errors matching configured Step 1 rules may be reported
        allowed_rule_cats = {
            (r.get('layer_a_id'), self.get_normalized_category(r.get('rule_type', '')))
            for r in rules
        }
        self.all_errors = [
            e for e in self.all_errors
            if (
                e.get('layer_a').id() if is_valid_qgis_obj(e.get('layer_a')) and hasattr(e.get('layer_a'), 'id') else None,
                self.get_normalized_category(e.get('type', ''))
            ) in allowed_rule_cats
        ]

        self.deduplicate_all_errors()
        self.apply_error_filter()
        n_tot = len(self.all_errors)
        self.lbl_status.setText(f"Audit completed ({len(rules)} Step 1 rules audited) | Total inconformities: {n_tot}.")

    def audit_line_topology_for_rule(self, rule_type, lyr_a, lyr_b, validate_extent=False):
        self.current_layer_a = lyr_a
        self.current_layer_b = lyr_b
        rule_cat = self.get_normalized_category(rule_type)

        if rule_cat in ('overlap_with', 'covered_by'):
            self.audit_line_interlayer_for_rule(rule_type, lyr_a, lyr_b, validate_extent)
            return

        start_count = len(self.all_errors)
        self.audit_line_topology(clear_errors=False)

        r_lower = str(rule_type).lower()
        new_errors = self.all_errors[start_count:]
        self.all_errors = self.all_errors[:start_count]

        for e in new_errors:
            err_type_str = str(e.get('type', ''))
            err_cat = self.get_normalized_category(err_type_str)
            match = (rule_cat != 'other' and rule_cat == err_cat)

            # Extra precision: if rule is specifically inter-layer line intersection with Layer B
            if match and 'layer b' in r_lower and rule_cat == 'line_crossing':
                if 'inter-layer' not in err_type_str.lower() and e.get('layer_b') is None:
                    match = False

            if match:
                e['rule_type'] = rule_type
                self.all_errors.append(e)

    def audit_line_interlayer_for_rule(self, rule_type, lyr_a, lyr_b, validate_extent=False):
        if not lyr_a or not is_valid_qgis_obj(lyr_a) or not lyr_b or not is_valid_qgis_obj(lyr_b):
            return

        rule_cat = self.get_normalized_category(rule_type)
        crs_a = lyr_a.crs() if hasattr(lyr_a, 'crs') else None
        is_geo = crs_a and hasattr(crs_a, 'isGeographic') and crs_a.isGeographic()
        eps_len = 1e-6 if is_geo else 0.001
        grow_dist = 1e-5 if is_geo else 0.01

        xform = None
        try:
            crs_b = lyr_b.crs() if hasattr(lyr_b, 'crs') else None
            if crs_a and crs_b and crs_a.isValid() and crs_b.isValid() and crs_a != crs_b:
                xform = QgsCoordinateTransform(crs_b, crs_a, QgsProject.instance())
        except Exception:
            xform = None

        lyr_b_is_line = self.is_line_layer(lyr_b) if hasattr(self, 'is_line_layer') else (lyr_b.geometryType() == QgsWkbTypes.GeometryType.LineGeometry)
        lyr_b_is_point = (lyr_b.geometryType() == QgsWkbTypes.GeometryType.PointGeometry)

        spatial_index_b = QgsSpatialIndex()
        feats_b_dict = {}
        for f_b in lyr_b.getFeatures():
            g_b_raw = f_b.geometry()
            if not g_b_raw or g_b_raw.isEmpty():
                continue
            g_b = QgsGeometry(g_b_raw)
            if xform:
                try:
                    g_b.transform(xform)
                except Exception as _exc:
                    _ignore_exc(_exc)
            if lyr_b_is_line:
                g_b = self.make_2d_line_geom(g_b)
            elif lyr_b.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                g_b = self.make_valid_polygon_geom(g_b)
            if not g_b or g_b.isEmpty():
                continue
            v_feat_b = QgsFeature(f_b)
            v_feat_b.setGeometry(g_b)
            feats_b_dict[f_b.id()] = g_b
            spatial_index_b.addFeature(v_feat_b)

        for f_a in lyr_a.getFeatures():
            g_a_raw = f_a.geometry()
            if not g_a_raw or g_a_raw.isEmpty():
                continue
            if validate_extent:
                try:
                    if not g_a_raw.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue
                except Exception as _exc:
                    _ignore_exc(_exc)

            g_a = self.make_2d_line_geom(g_a_raw)
            if not g_a or g_a.isEmpty():
                continue

            bbox_query = QgsRectangle(g_a.boundingBox())
            bbox_query.grow(grow_dist)
            candidates_b = spatial_index_b.intersects(bbox_query)

            if rule_cat == 'overlap_with':
                overlaps_found = False
                for f_b_id in candidates_b:
                    g_b = feats_b_dict.get(f_b_id)
                    if not g_b or g_b.isEmpty():
                        continue
                    if g_a.intersects(g_b):
                        if lyr_b_is_point:
                            overlaps_found = True
                            break
                        try:
                            inter = g_a.intersection(g_b)
                            if inter and not inter.isEmpty() and inter.length() > eps_len:
                                overlaps_found = True
                                break
                        except Exception as _exc:
                            _ignore_exc(_exc)

                if not overlaps_found:
                    len_m = g_a.length()
                    self.all_errors.append({
                        'id': len(self.all_errors) + 1,
                        'type': 'Does Not Overlap With Layer B',
                        'rule_type': rule_type,
                        'geom': g_a,
                        'area': len_m,
                        'layer_a': lyr_a,
                        'f1_id': f_a.id(),
                        'f1_area': len_m,
                        'layer_b': lyr_b,
                        'f2_id': None,
                        'status': self.check_err_status('Does Not Overlap With Layer B', f_a.id(), None, g_a, lyr_a)
                    })

            elif rule_cat == 'covered_by':
                g_covered_parts = None
                for f_b_id in candidates_b:
                    g_b = feats_b_dict.get(f_b_id)
                    if not g_b or g_b.isEmpty():
                        continue
                    if g_a.intersects(g_b):
                        try:
                            inter = g_a.intersection(g_b)
                            if inter and not inter.isEmpty():
                                line_parts = []
                                if inter.type() == QgsWkbTypes.GeometryType.LineGeometry:
                                    line_parts.append(inter)
                                elif inter.isMultipart() or inter.wkbType() == QgsWkbTypes.Type.GeometryCollection:
                                    for part in inter.asGeometryCollection():
                                        if part and not part.isEmpty() and part.type() == QgsWkbTypes.GeometryType.LineGeometry:
                                            line_parts.append(part)
                                for lp in line_parts:
                                    if g_covered_parts is None:
                                        g_covered_parts = lp
                                    else:
                                        g_covered_parts = g_covered_parts.combine(lp)
                        except Exception as _exc:
                            _ignore_exc(_exc)

                if g_covered_parts is None:
                    uncovered_geom = g_a
                else:
                    try:
                        uncovered_geom = g_a.difference(g_covered_parts)
                    except Exception:
                        uncovered_geom = g_a

                if uncovered_geom and not uncovered_geom.isEmpty():
                    # Keep only linear uncovered parts
                    if uncovered_geom.type() != QgsWkbTypes.GeometryType.LineGeometry:
                        u_lines = []
                        try:
                            for part in uncovered_geom.asGeometryCollection():
                                if part and not part.isEmpty() and part.type() == QgsWkbTypes.GeometryType.LineGeometry:
                                    u_lines.append(part)
                        except Exception as _exc:
                            _ignore_exc(_exc)
                        if u_lines:
                            uncovered_geom = QgsGeometry.unaryUnion(u_lines) if len(u_lines) > 1 else u_lines[0]
                        else:
                            uncovered_geom = None

                    if uncovered_geom and not uncovered_geom.isEmpty():
                        uncovered_len = uncovered_geom.length()
                        if uncovered_len > eps_len:
                            self.all_errors.append({
                                'id': len(self.all_errors) + 1,
                                'type': 'Not Covered By Layer B',
                                'rule_type': rule_type,
                                'geom': uncovered_geom,
                                'area': uncovered_len,
                                'layer_a': lyr_a,
                                'f1_id': f_a.id(),
                                'f1_area': g_a.length(),
                                'layer_b': lyr_b,
                                'f2_id': None,
                                'status': self.check_err_status('Not Covered By Layer B', f_a.id(), None, uncovered_geom, lyr_a)
                            })

    def audit_polygon_topology_for_rule(self, rule_type, lyr_a, lyr_b, validate_extent=False):
        self.current_layer_a = lyr_a
        self.current_layer_b = lyr_b
        feats_a = list(lyr_a.getFeatures())
        min_area_tol = max(0.0001, self.spin_min_area.value() if hasattr(self, 'spin_min_area') else 0.01)
        r_lower = rule_type.lower()

        # 1. Geometria Inválida OGC
        if "ogc" in r_lower or "inválida" in r_lower:
            for f in feats_a:
                raw_g = f.geometry()
                if not raw_g or raw_g.isEmpty():
                    continue
                if validate_extent and not raw_g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                if not raw_g.isGeosValid():
                    area_m2 = self.get_area_m2(raw_g, lyr_a)
                    self.all_errors.append({
                        'id': len(self.all_errors) + 1,
                        'type': 'Invalid Geometry (OGC)',
                        'rule_type': rule_type,
                        'geom': raw_g,
                        'area': area_m2,
                        'layer_a': lyr_a,
                        'f1_id': f.id(),
                        'f1_area': area_m2,
                        'layer_b': None,
                        'f2_id': None,
                        'status': self.check_err_status('Invalid Geometry (OGC)', f.id(), None)
                    })

        # 2. Multi-partes (MultiPolygon - 1 error per individual part so user can isolate specific parts)
        if "multi" in r_lower:
            for f in feats_a:
                raw_g = f.geometry()
                if not raw_g or raw_g.isEmpty():
                    continue
                if validate_extent and not raw_g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                wkb_flat = QgsWkbTypes.flatType(raw_g.wkbType())
                if wkb_flat == QgsWkbTypes.Type.MultiPolygon:
                    try:
                        part_geoms = self.extract_singlepart_geometries(raw_g)
                        if len(part_geoms) > 1:
                            total_parts = len(part_geoms)
                            for p_idx, p_geom in enumerate(part_geoms):
                                p_area = self.get_area_m2(p_geom, lyr_a)
                                self.all_errors.append({
                                    'id': len(self.all_errors) + 1,
                                    'type': 'Multi-Part Feature (MultiPolygon)',
                                    'rule_type': rule_type,
                                    'geom': p_geom,
                                    'area': p_area,
                                    'layer_a': lyr_a,
                                    'f1_id': f.id(),
                                    'f1_area': p_area,
                                    'part_idx': p_idx,
                                    'total_parts': total_parts,
                                    'layer_b': None,
                                    'f2_id': None,
                                    'status': self.check_err_status('Multi-Part Feature (MultiPolygon)', f.id(), None, p_geom, lyr_a)
                                })
                    except Exception as _exc:
                        _ignore_exc(_exc)

        # 3. Vértices Redundantes / Slivers
        if "vértic" in r_lower or "vertic" in r_lower or "redundant" in r_lower or "collinear" in r_lower or "sliver" in r_lower:
            for f in feats_a:
                raw_g = f.geometry()
                if not raw_g or raw_g.isEmpty():
                    continue
                if validate_extent and not raw_g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                if raw_g.isGeosValid():
                    try:
                        crs = lyr_a.crs() if (lyr_a and hasattr(lyr_a, 'crs')) else None
                        eps = 1e-7 if (crs and hasattr(crs, 'isGeographic') and crs.isGeographic()) else 0.001
                        simp_g = raw_g.simplify(eps)
                        if simp_g and not simp_g.isEmpty():
                            if len(raw_g.asWkt()) > len(simp_g.asWkt()) + 20:
                                area_m2 = self.get_area_m2(raw_g, lyr_a)
                                self.all_errors.append({
                                    'id': len(self.all_errors) + 1,
                                    'type': 'Redundant Vertices / Slivers',
                                    'rule_type': rule_type,
                                    'geom': raw_g,
                                    'area': area_m2,
                                    'layer_a': lyr_a,
                                    'f1_id': f.id(),
                                    'f1_area': area_m2,
                                    'layer_b': None,
                                    'f2_id': None,
                                    'status': self.check_err_status('Redundant Vertices / Slivers', f.id(), None)
                                })
                    except Exception as _exc:
                        _ignore_exc(_exc)

        # 4. Overlaps
        if ("sobreposi" in r_lower or "overlap" in r_lower) and ("with" not in r_lower and "sobrepor com" not in r_lower and "must overlap" not in r_lower):
            spatial_index = QgsSpatialIndex()
            feat_dict = {}
            for f in feats_a:
                g = self.make_valid_polygon_geom(f.geometry())
                if g and not g.isEmpty():
                    f_valid = QgsFeature(f)
                    f_valid.setGeometry(g)
                    feat_dict[f.id()] = (f_valid, g)
                    spatial_index.addFeature(f_valid)

            processed_pairs = set()
            for f1_id, (f1_v, g1) in feat_dict.items():
                bbox_query = QgsRectangle(g1.boundingBox())
                bbox_query.grow(0.001)

                candidate_ids = spatial_index.intersects(bbox_query)
                for f2_id in candidate_ids:
                    if f2_id <= f1_id:
                        continue
                    pair_key = (f1_id, f2_id)
                    if pair_key in processed_pairs:
                        continue
                    processed_pairs.add(pair_key)

                    if f2_id not in feat_dict:
                        continue
                    f2_v, g2 = feat_dict[f2_id]
                    if g1.intersects(g2):
                        try:
                            inter = g1.intersection(g2)
                            if inter and not inter.isEmpty():
                                poly_parts = self.extract_all_polygons(inter)
                                for sg in poly_parts:
                                    area_m2 = self.get_area_m2(sg, lyr_a)
                                    if area_m2 >= min_area_tol:
                                        err_type = 'Overlap'
                                        self.all_errors.append({
                                            'id': len(self.all_errors) + 1,
                                            'type': err_type,
                                            'rule_type': rule_type,
                                            'geom': sg,
                                            'area': area_m2,
                                            'layer_a': lyr_a,
                                            'f1_id': f1_id,
                                            'f1_area': self.get_area_m2(g1, lyr_a),
                                            'layer_b': lyr_a,
                                            'f2_id': f2_id,
                                            'f2_area': self.get_area_m2(g2, lyr_a),
                                            'status': self.check_err_status(err_type, f1_id, f2_id)
                                        })
                        except Exception as _exc:
                            _ignore_exc(_exc)

        # 5. Gaps
        if "lacuna" in r_lower or "gap" in r_lower:
            gap_tuples = self.extract_internal_gaps(feats_a, min_area_tol)
            for g_gap, area_m2 in gap_tuples:
                self.all_errors.append({
                    'id': len(self.all_errors) + 1,
                    'type': 'Gap',
                    'rule_type': rule_type,
                    'geom': g_gap,
                    'area': area_m2,
                    'layer_a': lyr_a,
                    'f1_id': None,
                    'layer_b': None,
                    'f2_id': None,
                    'status': self.check_err_status('Gap', None, None)
                })

        # 6. Deve sobrepor com (Inter-camadas)
        if "sobrepor com" in r_lower or "must overlap" in r_lower:
            if lyr_b and is_valid_qgis_obj(lyr_b):
                spatial_index_b = QgsSpatialIndex(lyr_b.getFeatures())
                feats_b_dict = {f.id(): f for f in lyr_b.getFeatures()}
                
                for f_a in feats_a:
                    g_a = f_a.geometry()
                    if not g_a or g_a.isEmpty():
                        continue
                    if validate_extent and not g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue
                    
                    bbox_query = QgsRectangle(g_a.boundingBox())
                    candidates_b = spatial_index_b.intersects(bbox_query)
                    
                    overlaps_found = False
                    for f_b_id in candidates_b:
                        f_b = feats_b_dict.get(f_b_id)
                        if f_b and f_b.geometry():
                            g_b = f_b.geometry()
                            if g_a.intersects(g_b):
                                try:
                                    inter = g_a.intersection(g_b)
                                    if inter and not inter.isEmpty():
                                        if g_a.type() == QgsWkbTypes.GeometryType.PolygonGeometry:
                                            if self.get_area_m2(inter, lyr_a) > 0.0001:
                                                overlaps_found = True
                                                break
                                        else:
                                            overlaps_found = True
                                            break
                                except Exception as _exc:
                                    _ignore_exc(_exc)
                    
                    if not overlaps_found:
                        area_m2 = self.get_area_m2(g_a, lyr_a) if g_a.type() == QgsWkbTypes.GeometryType.PolygonGeometry else 0.0
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Does Not Overlap With Layer B',
                            'rule_type': rule_type,
                            'geom': g_a,
                            'area': area_m2,
                            'layer_a': lyr_a,
                            'f1_id': f_a.id(),
                            'f1_area': area_m2,
                            'layer_b': lyr_b,
                            'f2_id': None,
                            'status': self.check_err_status('Does Not Overlap With Layer B', f_a.id(), None)
                        })

        # 6b. Duplicados (Must not have duplicates)
        if "duplicat" in r_lower or "coincident" in r_lower:
            spatial_index_dup = QgsSpatialIndex()
            feat_dict_dup = {}
            for f in feats_a:
                raw_g = f.geometry()
                if not raw_g or raw_g.isEmpty():
                    continue
                if validate_extent and not raw_g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                g = self.make_valid_polygon_geom(raw_g)
                if not g or g.isEmpty():
                    g = raw_g
                f_valid = QgsFeature(f)
                f_valid.setGeometry(g)
                feat_dict_dup[f.id()] = (f_valid, g)
                spatial_index_dup.addFeature(f_valid)

            processed_dup_pairs = set()
            crs_dup = lyr_a.crs() if (lyr_a and hasattr(lyr_a, 'crs')) else None
            is_geo_dup = crs_dup and hasattr(crs_dup, 'isGeographic') and crs_dup.isGeographic()
            grow_dup = 0.0001 if is_geo_dup else 0.01

            for f1_id, (f1_v, g1) in feat_dict_dup.items():
                bbox_q = QgsRectangle(g1.boundingBox())
                bbox_q.grow(grow_dup)
                cand_ids = spatial_index_dup.intersects(bbox_q)
                for f2_id in cand_ids:
                    if f2_id <= f1_id:
                        continue
                    pair_k = (f1_id, f2_id)
                    if pair_k in processed_dup_pairs:
                        continue
                    processed_dup_pairs.add(pair_k)
                    if f2_id not in feat_dict_dup:
                        continue
                    f2_v, g2 = feat_dict_dup[f2_id]
                    is_dup = False
                    try:
                        if g1.equals(g2):
                            is_dup = True
                        else:
                            sym = g1.symDifference(g2)
                            if sym is None or sym.isEmpty() or self.get_area_m2(sym, lyr_a) <= 1e-6:
                                is_dup = True
                    except Exception as _exc:
                        _ignore_exc(_exc)

                    if is_dup:
                        area_m2 = self.get_area_m2(g1, lyr_a)
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Duplicate Polygon',
                            'rule_type': rule_type,
                            'geom': g1,
                            'area': area_m2,
                            'layer_a': lyr_a,
                            'f1_id': f1_id,
                            'f1_area': area_m2,
                            'layer_b': lyr_a,
                            'f2_id': f2_id,
                            'f2_area': self.get_area_m2(g2, lyr_a),
                            'status': self.check_err_status('Duplicate Polygon', f1_id, f2_id, g1, lyr_a)
                        })

        # 7. Deve estar coberto por (Inter-camadas)
        if "coberto por" in r_lower or "covered by" in r_lower:
            if lyr_b and is_valid_qgis_obj(lyr_b):
                xform_b_to_a = None
                try:
                    if lyr_a.crs().isValid() and lyr_b.crs().isValid() and lyr_a.crs().authid() != lyr_b.crs().authid():
                        xform_b_to_a = QgsCoordinateTransform(lyr_b.crs(), lyr_a.crs(), QgsProject.instance())
                except Exception:
                    xform_b_to_a = None

                spatial_index_b = QgsSpatialIndex()
                feats_b_dict = {}
                for f_b in lyr_b.getFeatures():
                    g_b_raw = f_b.geometry()
                    if not g_b_raw or g_b_raw.isEmpty():
                        continue
                    g_b_use = QgsGeometry(g_b_raw)
                    if xform_b_to_a is not None:
                        try:
                            g_b_use.transform(xform_b_to_a)
                        except Exception as _exc:
                            _ignore_exc(_exc)
                    g_b_valid = self.make_valid_polygon_geom(g_b_use)
                    if not g_b_valid or g_b_valid.isEmpty():
                        g_b_valid = g_b_use
                    f_b_idx = QgsFeature(f_b)
                    f_b_idx.setGeometry(g_b_valid)
                    feats_b_dict[f_b.id()] = g_b_valid
                    spatial_index_b.addFeature(f_b_idx)

                for f_a in feats_a:
                    raw_g_a = f_a.geometry()
                    if not raw_g_a or raw_g_a.isEmpty():
                        continue
                    if validate_extent and not raw_g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue

                    g_a = self.make_valid_polygon_geom(raw_g_a)
                    if not g_a or g_a.isEmpty():
                        g_a = raw_g_a

                    bbox_query = QgsRectangle(g_a.boundingBox())
                    candidates_b = spatial_index_b.intersects(bbox_query)

                    intersecting_b = []
                    for f_b_id in candidates_b:
                        g_b = feats_b_dict.get(f_b_id)
                        if g_b and not g_b.isEmpty() and g_a.intersects(g_b):
                            intersecting_b.append(g_b)

                    if not intersecting_b:
                        uncovered_raw = g_a
                    else:
                        try:
                            b_union = QgsGeometry.unaryUnion(intersecting_b) if len(intersecting_b) > 1 else intersecting_b[0]
                            uncovered_raw = g_a.difference(b_union)
                        except Exception:
                            uncovered_raw = g_a

                    if uncovered_raw and not uncovered_raw.isEmpty():
                        if g_a.type() == QgsWkbTypes.GeometryType.PolygonGeometry:
                            poly_parts = self.extract_all_polygons(uncovered_raw)
                            valid_parts = [p for p in poly_parts if self.get_area_m2(p, lyr_a) > min_area_tol]
                            if not valid_parts:
                                continue
                            uncovered_geom = QgsGeometry.unaryUnion(valid_parts) if len(valid_parts) > 1 else valid_parts[0]
                            uncovered_area = self.get_area_m2(uncovered_geom, lyr_a)
                        else:
                            uncovered_geom = uncovered_raw
                            uncovered_area = uncovered_geom.length()

                        if uncovered_geom and not uncovered_geom.isEmpty() and uncovered_area > min_area_tol:
                            self.all_errors.append({
                                'id': len(self.all_errors) + 1,
                                'type': 'Not Covered By Layer B',
                                'rule_type': rule_type,
                                'geom': uncovered_geom,
                                'area': uncovered_area,
                                'layer_a': lyr_a,
                                'f1_id': f_a.id(),
                                'f1_area': self.get_area_m2(g_a, lyr_a),
                                'layer_b': lyr_b,
                                'f2_id': None,
                                'status': self.check_err_status('Not Covered By Layer B', f_a.id(), None, uncovered_geom, lyr_a)
                            })


    
    def measure_distance_m(self, pt_a, pt_b, layer):
        try:
            if layer and hasattr(layer, 'crs') and layer.crs().isValid():
                da = QgsDistanceArea()
                da.setSourceCrs(layer.crs(), QgsProject.instance().transformContext())
                if da.willUseEllipsoid():
                    da.setEllipsoid(QgsProject.instance().ellipsoid())
                return da.measureLine(pt_a, pt_b)
        except Exception as _exc:
            _ignore_exc(_exc)
        return math.hypot(pt_a.x() - pt_b.x(), pt_a.y() - pt_b.y())

    def audit_point_topology_for_rule(self, rule_type, lyr_a, lyr_b, validate_extent=False):
        self.current_layer_a = lyr_a
        self.current_layer_b = lyr_b
        feats_a = list(lyr_a.getFeatures())
        min_dist_tol = max(0.0001, self.spin_min_area.value() if hasattr(self, 'spin_min_area') else 0.01)
        r_lower = str(rule_type).lower()

        crs_a = lyr_a.crs() if (lyr_a and hasattr(lyr_a, 'crs')) else None
        is_geo_a = crs_a and hasattr(crs_a, 'isGeographic') and crs_a.isGeographic()
        # Conversion factor for spatial index bounding box query
        deg_tol = max(0.000001, (min_dist_tol / 111320.0) * 1.5) if is_geo_a else max(0.01, min_dist_tol * 1.5)
        exact_eps_m = 0.0005  # 0.5 mm exact coincidence tolerance

        # 1. Multi-partes (MultiPoint) - 1 erro por parte individual
        if "multi" in r_lower:
            for f in feats_a:
                raw_g = f.geometry()
                if not raw_g or raw_g.isEmpty():
                    continue
                if validate_extent and not raw_g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                wkb_flat = QgsWkbTypes.flatType(raw_g.wkbType())
                if wkb_flat == QgsWkbTypes.Type.MultiPoint or raw_g.isMultipart():
                    try:
                        part_geoms = self.extract_singlepart_geometries(raw_g)
                        if len(part_geoms) > 1:
                            total_parts = len(part_geoms)
                            for p_idx, p_geom in enumerate(part_geoms):
                                self.all_errors.append({
                                    'id': len(self.all_errors) + 1,
                                    'type': 'Multi-Part Feature (MultiPoint)',
                                    'rule_type': rule_type,
                                    'geom': p_geom,
                                    'area': 0.0,
                                    'layer_a': lyr_a,
                                    'f1_id': f.id(),
                                    'f1_area': 0.0,
                                    'part_idx': p_idx,
                                    'total_parts': total_parts,
                                    'layer_b': None,
                                    'f2_id': None,
                                    'status': self.check_err_status('Multi-Part Feature (MultiPoint)', f.id(), None, p_geom, lyr_a)
                                })
                    except Exception as _exc:
                        _ignore_exc(_exc)

        # 2. Pontos Duplicados / Sobrepostos / Próximos (Must not have duplicates)
        if "duplicat" in r_lower or "disjoint" in r_lower or "coincident" not in r_lower and "sobreposi" in r_lower:
            spatial_idx = QgsSpatialIndex()
            feat_dict = {}
            for f in feats_a:
                g = f.geometry()
                if not g or g.isEmpty():
                    continue
                if validate_extent and not g.boundingBox().intersects(self.iface.mapCanvas().extent()):
                    continue
                feat_dict[f.id()] = (f, g)
                spatial_idx.addFeature(f)

            processed_pairs = set()
            for f1_id, (f1, g1) in feat_dict.items():
                px1, py1 = self.get_xy(g1)
                if px1 is None or py1 is None:
                    continue
                pt1 = QgsPointXY(px1, py1)
                bbox_q = QgsRectangle(g1.boundingBox())
                bbox_q.grow(deg_tol)
                cand_ids = spatial_idx.intersects(bbox_q)
                for f2_id in cand_ids:
                    if f2_id <= f1_id or (f1_id, f2_id) in processed_pairs:
                        continue
                    processed_pairs.add((f1_id, f2_id))
                    if f2_id not in feat_dict:
                        continue
                    f2, g2 = feat_dict[f2_id]
                    px2, py2 = self.get_xy(g2)
                    if px2 is None or py2 is None:
                        continue
                    pt2 = QgsPointXY(px2, py2)
                    dist_m = self.measure_distance_m(pt1, pt2, lyr_a)
                    if g1.equals(g2) or dist_m <= min_dist_tol:
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Duplicate Point',
                            'rule_type': rule_type,
                            'geom': g1,
                            'area': dist_m,
                            'layer_a': lyr_a,
                            'f1_id': f1_id,
                            'f1_area': 0.0,
                            'layer_b': lyr_a,
                            'f2_id': f2_id,
                            'f2_area': 0.0,
                            'status': self.check_err_status('Duplicate Point', f1_id, f2_id, g1, lyr_a)
                        })

        # Helper to prepare Layer B geometries transformed to CRS of Layer A
        def get_transformed_layer_b_geoms():
            b_geoms = []
            if not lyr_b or not is_valid_qgis_obj(lyr_b):
                return b_geoms, None, {}
            xform_b = None
            try:
                crs_b = lyr_b.crs() if hasattr(lyr_b, 'crs') else None
                if crs_a and crs_b and crs_a.isValid() and crs_b.isValid() and crs_a.authid() != crs_b.authid():
                    xform_b = QgsCoordinateTransform(crs_b, crs_a, QgsProject.instance())
            except Exception:
                xform_b = None

            sp_b = QgsSpatialIndex()
            dict_b = {}
            for fb in lyr_b.getFeatures():
                gb = fb.geometry()
                if not gb or gb.isEmpty():
                    continue
                gb_t = QgsGeometry(gb)
                if xform_b:
                    try:
                        gb_t.transform(xform_b)
                    except Exception as _exc:
                        _ignore_exc(_exc)
                vf = QgsFeature(fb)
                vf.setGeometry(gb_t)
                sp_b.addFeature(vf)
                dict_b[fb.id()] = gb_t
                b_geoms.append((fb.id(), gb_t))
            return b_geoms, sp_b, dict_b

        # 3. Must be coincident with (Layer B)
        if "coincident" in r_lower or "coincide" in r_lower:
            b_geoms, sp_b, dict_b = get_transformed_layer_b_geoms()
            if sp_b is not None and b_geoms:
                for f_a in feats_a:
                    g_a = f_a.geometry()
                    if not g_a or g_a.isEmpty():
                        continue
                    if validate_extent and not g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue
                    px, py = self.get_xy(g_a)
                    if px is None or py is None:
                        continue
                    pt_a = QgsPointXY(px, py)
                    nearest_ids = sp_b.nearestNeighbor(pt_a, 5)
                    best_dist_m = 1e18
                    best_pt = None
                    coincident = False
                    for fb_id in nearest_ids:
                        gb = dict_b.get(fb_id)
                        if not gb or gb.isEmpty():
                            continue
                        try:
                            n_geom = gb.nearestPoint(g_a)
                            nx, ny = self.get_xy(n_geom)
                            if nx is not None and ny is not None:
                                pt_b = QgsPointXY(nx, ny)
                                d_m = self.measure_distance_m(pt_a, pt_b, lyr_a)
                                if d_m < best_dist_m:
                                    best_dist_m = d_m
                                    best_pt = pt_b
                                if d_m <= exact_eps_m:
                                    coincident = True
                                    break
                        except Exception as _exc:
                            _ignore_exc(_exc)
                    if not coincident:
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Not Coincident With Layer B',
                            'rule_type': rule_type,
                            'geom': g_a,
                            'area': best_dist_m if best_dist_m < 1e17 else 0.0,
                            'layer_a': lyr_a,
                            'f1_id': f_a.id(),
                            'f1_area': 0.0,
                            'layer_b': lyr_b,
                            'f2_id': None,
                            'target_pt': best_pt,
                            'status': self.check_err_status('Not Coincident With Layer B', f_a.id(), None, g_a, lyr_a)
                        })

        # 4. Must be properly inside polygon (Layer B)
        if "inside" in r_lower or "contido" in r_lower:
            b_geoms, sp_b, dict_b = get_transformed_layer_b_geoms()
            if sp_b is not None and b_geoms:
                for f_a in feats_a:
                    g_a = f_a.geometry()
                    if not g_a or g_a.isEmpty():
                        continue
                    if validate_extent and not g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue
                    px, py = self.get_xy(g_a)
                    if px is None or py is None:
                        continue
                    pt_a = QgsPointXY(px, py)
                    cand_ids = sp_b.intersects(g_a.boundingBox())
                    properly_inside = False
                    for fb_id in cand_ids:
                        gb = dict_b.get(fb_id)
                        if not gb or gb.isEmpty():
                            continue
                        try:
                            if gb.contains(g_a) and not gb.touches(g_a):
                                properly_inside = True
                                break
                        except Exception as _exc:
                            _ignore_exc(_exc)

                    if not properly_inside:
                        nearest_ids = sp_b.nearestNeighbor(pt_a, 3)
                        best_dist_m = 1e18
                        best_pt = None
                        for fb_id in nearest_ids:
                            gb = dict_b.get(fb_id)
                            if not gb or gb.isEmpty():
                                continue
                            try:
                                pos_g = gb.pointOnSurface()
                                nx, ny = self.get_xy(pos_g)
                                n_edge = gb.nearestPoint(g_a)
                                ex, ey = self.get_xy(n_edge)
                                d_m = self.measure_distance_m(pt_a, QgsPointXY(ex, ey), lyr_a) if (ex is not None and ey is not None) else 0.0
                                if d_m < best_dist_m and nx is not None and ny is not None:
                                    best_dist_m = d_m
                                    best_pt = QgsPointXY(nx, ny)
                            except Exception as _exc:
                                _ignore_exc(_exc)
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Not Inside Polygon (Layer B)',
                            'rule_type': rule_type,
                            'geom': g_a,
                            'area': best_dist_m if best_dist_m < 1e17 else 0.0,
                            'layer_a': lyr_a,
                            'f1_id': f_a.id(),
                            'f1_area': 0.0,
                            'layer_b': lyr_b,
                            'f2_id': None,
                            'target_pt': best_pt,
                            'status': self.check_err_status('Not Inside Polygon (Layer B)', f_a.id(), None, g_a, lyr_a)
                        })

        # 5. Must be covered by line (Layer B)
        if ("covered by line" in r_lower or "coberto por linha" in r_lower) and "endpoint" not in r_lower:
            b_geoms, sp_b, dict_b = get_transformed_layer_b_geoms()
            if sp_b is not None and b_geoms:
                for f_a in feats_a:
                    g_a = f_a.geometry()
                    if not g_a or g_a.isEmpty():
                        continue
                    if validate_extent and not g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                        continue
                    px, py = self.get_xy(g_a)
                    if px is None or py is None:
                        continue
                    pt_a = QgsPointXY(px, py)
                    nearest_ids = sp_b.nearestNeighbor(pt_a, 5)
                    best_dist_m = 1e18
                    best_pt = None
                    covered = False
                    for fb_id in nearest_ids:
                        gb = dict_b.get(fb_id)
                        if not gb or gb.isEmpty():
                            continue
                        try:
                            n_geom = gb.nearestPoint(g_a)
                            nx, ny = self.get_xy(n_geom)
                            if nx is not None and ny is not None:
                                pt_b = QgsPointXY(nx, ny)
                                d_m = self.measure_distance_m(pt_a, pt_b, lyr_a)
                                if d_m < best_dist_m:
                                    best_dist_m = d_m
                                    best_pt = pt_b
                                if d_m <= exact_eps_m:
                                    covered = True
                                    break
                        except Exception as _exc:
                            _ignore_exc(_exc)
                    if not covered:
                        self.all_errors.append({
                            'id': len(self.all_errors) + 1,
                            'type': 'Not Covered By Line (Layer B)',
                            'rule_type': rule_type,
                            'geom': g_a,
                            'area': best_dist_m if best_dist_m < 1e17 else 0.0,
                            'layer_a': lyr_a,
                            'f1_id': f_a.id(),
                            'f1_area': 0.0,
                            'layer_b': lyr_b,
                            'f2_id': None,
                            'target_pt': best_pt,
                            'status': self.check_err_status('Not Covered By Line (Layer B)', f_a.id(), None, g_a, lyr_a)
                        })

        # 6. Must be covered by endpoint of (Layer B)
        if "endpoint" in r_lower or "extremidade" in r_lower:
            b_geoms, _, _ = get_transformed_layer_b_geoms()
            if b_geoms:
                ep_index = QgsSpatialIndex()
                ep_dict = {}
                ep_counter = 1
                for _, gb in b_geoms:
                    eps_xy = self.extract_all_line_endpoints(gb)
                    for ep in eps_xy:
                        ef = QgsFeature(ep_counter)
                        ef.setGeometry(QgsGeometry.fromPointXY(ep))
                        ep_index.addFeature(ef)
                        ep_dict[ep_counter] = ep
                        ep_counter += 1

                if ep_dict:
                    for f_a in feats_a:
                        g_a = f_a.geometry()
                        if not g_a or g_a.isEmpty():
                            continue
                        if validate_extent and not g_a.boundingBox().intersects(self.iface.mapCanvas().extent()):
                            continue
                        px, py = self.get_xy(g_a)
                        if px is None or py is None:
                            continue
                        pt_a = QgsPointXY(px, py)
                        nearest_ids = ep_index.nearestNeighbor(pt_a, 3)
                        best_dist_m = 1e18
                        best_pt = None
                        covered = False
                        for eid in nearest_ids:
                            ep = ep_dict.get(eid)
                            if not ep:
                                continue
                            d_m = self.measure_distance_m(pt_a, ep, lyr_a)
                            if d_m < best_dist_m:
                                best_dist_m = d_m
                                best_pt = ep
                            if d_m <= exact_eps_m:
                                covered = True
                                break
                        if not covered:
                            self.all_errors.append({
                                'id': len(self.all_errors) + 1,
                                'type': 'Not Covered By Endpoint (Layer B)',
                                'rule_type': rule_type,
                                'geom': g_a,
                                'area': best_dist_m if best_dist_m < 1e17 else 0.0,
                                'layer_a': lyr_a,
                                'f1_id': f_a.id(),
                                'f1_area': 0.0,
                                'layer_b': lyr_b,
                                'f2_id': None,
                                'target_pt': best_pt,
                                'status': self.check_err_status('Not Covered By Endpoint (Layer B)', f_a.id(), None, g_a, lyr_a)
                            })

    def deduplicate_all_errors(self):
        """Deduplicates self.all_errors so that the exact same topological issue is never reported multiple times."""
        if not hasattr(self, 'all_errors') or not self.all_errors:
            return

        unique_errors = []
        seen_signatures = set()

        for err in self.all_errors:
            if not err or not isinstance(err, dict):
                continue

            geom = err.get('geom')
            cat = self.get_normalized_category(err)
            lyr_a = err.get('layer_a', getattr(self, 'current_layer_a', None))
            lyr_a_id = lyr_a.id() if (is_valid_qgis_obj(lyr_a) and hasattr(lyr_a, 'id')) else ''
            f1_id = err.get('f1_id')
            f2_id = err.get('f2_id')

            px, py = None, None
            if geom and not geom.isEmpty():
                try:
                    px, py = self.get_xy(geom)
                except Exception as _exc:
                    _ignore_exc(_exc)

            if px is None or py is None:
                x_key, y_key = 0.0, 0.0
            else:
                x_key, y_key = round(px, 5), round(py, 5)

            f_ids = sorted([str(fid) for fid in [f1_id, f2_id] if fid is not None])
            f_key = '_'.join(f_ids)

            if cat == 'dangle':
                sig = ('dangle', lyr_a_id, str(f1_id), x_key, y_key)
            elif cat in ['pseudo_node', 'line_crossing']:
                sig = (cat, lyr_a_id, x_key, y_key, f_key)
            elif cat in ['duplicate', 'overlap', 'gap']:
                sig = (cat, lyr_a_id, f_key, x_key, y_key)
            elif cat in ['redundant_vertices', 'invalid_geometry']:
                sig = (cat, lyr_a_id, str(f1_id))
            elif cat == 'multipart':
                cent_x, cent_y = x_key, y_key
                if geom and not geom.isEmpty():
                    try:
                        c_g = geom.centroid()
                        if c_g and not c_g.isEmpty():
                            cx, cy = self.get_xy(c_g)
                            if cx is not None and cy is not None:
                                cent_x, cent_y = round(cx, 5), round(cy, 5)
                    except Exception as _exc:
                        _ignore_exc(_exc)
                sig = (cat, lyr_a_id, str(f1_id), cent_x, cent_y, round(err.get('area', 0.0), 4))
            else:
                sig = (cat, lyr_a_id, str(f1_id), str(f2_id), x_key, y_key)

            if sig not in seen_signatures:
                seen_signatures.add(sig)
                unique_errors.append(err)

        for i, err in enumerate(unique_errors):
            err['id'] = i + 1

        self.all_errors = unique_errors


    def update_error_filter_combo(self, rules=None):
        if not hasattr(self, 'combo_error_type'):
            return
        if rules is None:
            rules = TopologyRulesDialog.get_project_rules()

        selected_layer_a_id = None
        if hasattr(self, 'combo_layer_a') and self.combo_layer_a and self.combo_layer_a.count() > 0:
            selected_layer_a_id = self.combo_layer_a.currentData()
        if not selected_layer_a_id and hasattr(self, 'current_layer_a') and is_valid_qgis_obj(self.current_layer_a) and hasattr(self.current_layer_a, 'id'):
            selected_layer_a_id = self.current_layer_a.id()

        curr_text = self.combo_error_type.currentText() if hasattr(self, 'combo_error_type') else ''
        self.combo_error_type.blockSignals(True)
        self.combo_error_type.clear()

        self.combo_error_type.addItem("All Errors (Step 1 Rules)")

        if rules:
            seen_rule_types = set()
            for r in rules:
                lyr_a_id = r.get('layer_a_id')
                if not selected_layer_a_id or lyr_a_id == selected_layer_a_id:
                    rtype = r.get('rule_type', '')
                    if rtype and rtype not in seen_rule_types:
                        seen_rule_types.add(rtype)
                        self.combo_error_type.addItem(rtype)

        idx = self.combo_error_type.findText(curr_text)
        if idx >= 0:
            self.combo_error_type.setCurrentIndex(idx)
        else:
            self.combo_error_type.setCurrentIndex(0)

        self.combo_error_type.blockSignals(False)

    def apply_error_filter(self):
        selected_layer_a_id = None
        if hasattr(self, 'combo_layer_a') and self.combo_layer_a and self.combo_layer_a.count() > 0:
            selected_layer_a_id = self.combo_layer_a.currentData()
        elif hasattr(self, 'current_layer_a') and is_valid_qgis_obj(self.current_layer_a) and hasattr(self.current_layer_a, 'id'):
            selected_layer_a_id = self.current_layer_a.id()

        layer_errors = []
        if selected_layer_a_id:
            for e in self.all_errors:
                lyr_a = e.get('layer_a')
                if is_valid_qgis_obj(lyr_a) and hasattr(lyr_a, 'id') and lyr_a.id() == selected_layer_a_id:
                    layer_errors.append(e)
        else:
            layer_errors = list(self.all_errors)

        if not hasattr(self, 'combo_error_type') or self.combo_error_type.count() == 0:
            base_errors = list(layer_errors)
        else:
            filter_text = self.combo_error_type.currentText()
            if not filter_text or "all errors" in filter_text.lower():
                base_errors = list(layer_errors)
            else:
                base_errors = [e for e in layer_errors if self.matches_rule_filter(e, filter_text)]

        show_resolved = hasattr(self, 'chk_show_resolved') and self.chk_show_resolved.isChecked()
        if show_resolved:
            active_errors = list(base_errors)
        else:
            active_errors = [e for e in base_errors if not self.is_error_fixed(e)]

        if hasattr(self, 'chk_show_only_selected') and self.chk_show_only_selected.isChecked():
            sel_ids = getattr(self, 'selected_err_ids', set())
            self.filtered_errors = [e for e in active_errors if e.get('id') in sel_ids]
        else:
            self.filtered_errors = list(active_errors)

        self.populate_table()

        if hasattr(self, 'chk_show_only_selected') and self.chk_show_only_selected.isChecked():
            self.select_table_rows(range(len(self.filtered_errors)), scrollTo=False)
        elif hasattr(self, 'selected_err_ids') and self.selected_err_ids:
            matching_rows = [idx for idx, e in enumerate(self.filtered_errors) if e.get('id') in self.selected_err_ids]
            if matching_rows:
                self.select_table_rows(matching_rows, scrollTo=False)

        self.update_map_highlights()
        self.on_select_error()

    def matches_rule_filter(self, err, filter_text):
        if not err or not filter_text or "all errors" in filter_text.lower():
            return True

        rule_t = str(err.get('rule_type', '')).strip()
        err_t = str(err.get('type', '')).strip()
        cat_k = self.get_normalized_category(err)
        clean_f = filter_text.lower().replace("regra:", "").replace("apenas", "").replace("must not have", "").replace("must not", "").strip()

        if rule_t == filter_text or rule_t.lower() == filter_text.lower():
            return True

        if cat_k == 'dangle' and ("dangle" in clean_f or "ponta" in clean_f or "solta" in clean_f):
            return True
        if cat_k == 'pseudo_node' and ("pseudo" in clean_f):
            return True
        if cat_k == 'line_crossing' and ("cruzamento" in clean_f or "crossing" in clean_f or "interseção" in clean_f):
            return True
        if cat_k == 'overlap' and ("overlap" in clean_f or "sobreposi" in clean_f):
            return True
        if cat_k == 'gap' and ("gap" in clean_f or "lacuna" in clean_f or "vazio" in clean_f):
            return True
        if cat_k == 'invalid_geometry' and ("invalid" in clean_f or "inválid" in clean_f or "ogc" in clean_f):
            return True
        if cat_k == 'duplicate' and ("duplicate" in clean_f or "duplicad" in clean_f or "coincident" in clean_f):
            return True
        if cat_k == 'redundant_vertices' and ("vertice" in clean_f or "vértice" in clean_f or "redundant" in clean_f or "colinear" in clean_f):
            return True
        if cat_k == 'multipart' and ("multi" in clean_f):
            return True
        if cat_k == 'coincident_with' and ("coincident" in clean_f or "coincide" in clean_f):
            return True
        if cat_k == 'covered_by_endpoint' and ("endpoint" in clean_f or "extremidade" in clean_f):
            return True
        if cat_k == 'covered_by_line' and ("covered by line" in clean_f or "coberto por linha" in clean_f):
            return True
        if cat_k == 'inside_polygon' and ("inside" in clean_f or "contido" in clean_f):
            return True

        if clean_f in rule_t.lower() or clean_f in err_t.lower() or rule_t.lower() in clean_f or err_t.lower() in clean_f:
            return True

        return False


    def populate_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for err in self.filtered_errors:
            row = self.table.rowCount()
            self.table.insertRow(row)

            item_id = QTableWidgetItem(str(err['id']))
            self.table.setItem(row, 0, item_id)
            self.table.setItem(row, 1, QTableWidgetItem(err['type']))
            self.table.setItem(row, 2, QTableWidgetItem(f"{err['area']:.6f}"))

            item_status = QTableWidgetItem()
            st_val = err.get('status', 'Pendente')
            sig = self.get_err_sig(err)

            fixed_set = getattr(self, 'user_fixed_signatures', set())
            exc_set = getattr(self, 'user_exceptions', set())

            is_fixed = (
                st_val == 'Corrigido'
                or sig in fixed_set
                or sig in exc_set
            )

            item_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if is_fixed:
                item_status.setText("✅ Fixed")
                item_status.setForeground(QColor(19, 115, 51))
                item_status.setBackground(QColor(230, 244, 234))
            else:
                item_status.setText("❌ Pending")
                item_status.setForeground(QColor(197, 34, 31))
                item_status.setBackground(QColor(252, 232, 230))
            self.table.setItem(row, 3, item_status)

            action_str = err.get('action_applied', '')
            if (not action_str or action_str in ["✅ Fixed", "Fixed", "Corrigido", "Resolution Completed"]) and is_fixed:
                action_str = self.get_err_action_applied(err)
            if not action_str or action_str in ["✅ Fixed", "Fixed", "Corrigido", "Resolution Completed"]:
                action_str = self.get_default_action_for_type(err) if is_fixed else "-"
            self.table.setItem(row, 4, QTableWidgetItem(action_str))

        self.table.blockSignals(False)
        n_pend = sum(1 for e in self.filtered_errors if e.get('status') != 'Corrigido' and self.get_err_sig(e) not in getattr(self, 'user_fixed_signatures', set()) and self.get_err_sig(e) not in getattr(self, 'user_exceptions', set()))
        n_fixed = len(self.filtered_errors) - n_pend
        self.lbl_status.setText(f"Showing {len(self.filtered_errors)} of {len(self.all_errors)} issues | Pending: {n_pend} | Fixed: {n_fixed}")
    def clear_all_rubber_bands(self):
        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        scene = canvas.scene() if (canvas and hasattr(canvas, 'scene')) else None
        for rb in self.rubber_bands:
            try:
                rb.reset()
                rb.hide()
                if scene:
                    scene.removeItem(rb)
            except Exception as _exc:
                _ignore_exc(_exc)
        self.rubber_bands = []

        if hasattr(self, 'selection_rubber_bands'):
            for rb in self.selection_rubber_bands:
                try:
                    rb.reset()
                    rb.hide()
                    if scene:
                        scene.removeItem(rb)
                except Exception as _exc:
                    _ignore_exc(_exc)
            self.selection_rubber_bands = []

        if hasattr(self, 'selection_rubber_band') and self.selection_rubber_band:
            try:
                self.selection_rubber_band.reset()
                self.selection_rubber_band.hide()
                if scene:
                    scene.removeItem(self.selection_rubber_band)
            except Exception as _exc:
                _ignore_exc(_exc)
            self.selection_rubber_band = None

        for attr in ['selection_rubber_band_red', 'selection_rubber_band_green']:
            if hasattr(self, attr):
                rb_item = getattr(self, attr)
                if rb_item:
                    try:
                        rb_item.reset()
                        rb_item.hide()
                        if scene:
                            scene.removeItem(rb_item)
                    except Exception as _exc:
                        _ignore_exc(_exc)
                    setattr(self, attr, None)

        if hasattr(self, 'selection_line_rubber_band') and self.selection_line_rubber_band:
            try:
                self.selection_line_rubber_band.reset()
                self.selection_line_rubber_band.hide()
                if scene:
                    scene.removeItem(self.selection_line_rubber_band)
            except Exception as _exc:
                _ignore_exc(_exc)
            self.selection_line_rubber_band = None

        if self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().refresh()

    def on_highlight_toggled(self, checked):
        if not checked:
            self.clear_all_rubber_bands()
        else:
            self.update_map_highlights()

    def update_map_highlights(self):
        self.clear_all_rubber_bands()

        if not self.chk_highlight.isChecked():
            return

        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if not canvas:
            return

        ref_layer = getattr(self, 'current_layer_a', None)
        if not is_valid_qgis_obj(ref_layer):
            self.current_layer_a = None
            return

        for err in self.filtered_errors:
            if self.is_error_fixed(err):
                continue
            geom = err.get('geom')
            if not geom or geom.isEmpty():
                continue

            try:
                err_layer = err.get('layer_a', ref_layer)
                if not err_layer:
                    err_layer = ref_layer

                wkb_type = geom.wkbType()
                geom_type = QgsWkbTypes.geometryType(wkb_type)
                err_type = err.get('type', '')

                if self.get_normalized_category(err) == 'redundant_vertices' or "Vértices" in err_type or "Redundantes" in err_type or "Redundant" in err_type:
                    try:
                        f1_id = err.get('f1_id')
                        feat = err_layer.getFeature(f1_id) if (f1_id is not None and err_layer and hasattr(err_layer, 'getFeature')) else None
                        g_feat = feat.geometry() if (feat and feat.isValid()) else geom

                        red_pts, green_pts = self.classify_feature_vertices(g_feat, fid=f1_id, other_nodes_dict=getattr(self, 'node_to_fids', {}))

                        if red_pts:
                            rb_red = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PointGeometry)
                            rb_red.setIcon(QgsRubberBand.IconType.ICON_FULL_DIAMOND)
                            rb_red.setIconSize(8)
                            rb_red.setColor(QColor(255, 30, 30, 255))
                            rb_red.setFillColor(QColor(255, 30, 30, 255))
                            multi_red = QgsGeometry.fromMultiPointXY([QgsPointXY(p[0], p[1]) for p in red_pts])
                            rb_red.setToGeometry(multi_red, err_layer)
                            rb_red.show()
                            self.rubber_bands.append(rb_red)
                        continue
                    except Exception as _exc:
                        _ignore_exc(_exc)
                    continue
                elif geom_type == QgsWkbTypes.GeometryType.PointGeometry:
                    rb = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PointGeometry)
                    if "Ponta Solta" in err_type or "Dangle" in err_type:
                        rb.setColor(QColor(255, 215, 0, 255))      # Dourado para Dangles
                        rb.setFillColor(QColor(255, 215, 0, 255))
                        rb.setIcon(QgsRubberBand.IconType.ICON_FULL_DIAMOND)
                        rb.setIconSize(8)
                    elif "Pseudo-Nó" in err_type:
                        rb.setColor(QColor(180, 0, 220, 255))      # Violeta para Pseudo-Nós
                        rb.setFillColor(QColor(180, 0, 220, 255))
                        rb.setIcon(QgsRubberBand.IconType.ICON_FULL_DIAMOND)
                        rb.setIconSize(8)
                    elif "Cruzamento" in err_type or "Auto-interseção" in err_type or "Laço" in err_type:
                        rb.setColor(QColor(255, 30, 30, 255))       # Vermelho Vívido para Cruzamentos
                        rb.setFillColor(QColor(255, 30, 30, 255))
                        rb.setIcon(QgsRubberBand.IconType.ICON_X)
                        rb.setIconSize(8)
                    else:
                        rb.setColor(QColor(255, 0, 0, 255))        # Vermelho Padrão
                        rb.setFillColor(QColor(255, 0, 0, 255))
                        rb.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
                        rb.setIconSize(7)
                    rb.setToGeometry(geom, err_layer)

                elif geom_type == QgsWkbTypes.GeometryType.LineGeometry:
                    rb = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.LineGeometry)
                    if "Cruzamento" in err_type or "Auto-interseção" in err_type or "Laço" in err_type:
                        rb.setColor(QColor(255, 50, 50, 255))       # Vermelho Vívido para Linhas
                        rb.setWidth(2)
                    elif "Duplicada" in err_type or "Duplicate" in err_type:
                        rb.setColor(QColor(160, 0, 0, 255))        # Vinho para Duplicados
                        rb.setWidth(2)
                    elif "Multi-partes" in err_type or "Vértices" in err_type:
                        rb.setColor(QColor(0, 180, 220, 255))      # Ciano para Vértices/Multi-partes
                        rb.setWidth(2)
                    elif "Inválida" in err_type:
                        rb.setColor(QColor(220, 0, 220, 255))      # Púrpura para Geometrias Inválidas
                        rb.setWidth(2)
                    else:
                        rb.setColor(QColor(255, 0, 0, 255))        # Vermelho Padrão
                        rb.setWidth(2)
                    rb.setToGeometry(geom, err_layer)

                else: # PolygonGeometry
                    rb = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
                    if "Lacuna" in err_type:
                        rb.setColor(QColor(255, 140, 0, 230))      # Laranja para Lacunas
                        rb.setFillColor(QColor(255, 140, 0, 120))
                        rb.setWidth(2)
                    elif "Inválida" in err_type:
                        rb.setColor(QColor(220, 0, 220, 230))      # Púrpura
                        rb.setFillColor(QColor(220, 0, 220, 140))
                        rb.setWidth(2)
                    elif "Duplicada" in err_type or "Duplicate" in err_type:
                        rb.setColor(QColor(160, 0, 0, 230))        # Vinho
                        rb.setFillColor(QColor(160, 0, 0, 140))
                        rb.setWidth(2)
                    elif "Multi-partes" in err_type or "Vértices" in err_type:
                        rb.setColor(QColor(0, 180, 220, 230))      # Ciano
                        rb.setFillColor(QColor(0, 180, 220, 120))
                        rb.setWidth(2)
                    else:
                        rb.setColor(QColor(255, 0, 0, 230))        # Vermelho para Sobreposições
                        rb.setFillColor(QColor(255, 0, 0, 120))
                        rb.setWidth(2)
                    rb.setToGeometry(geom, err_layer)

                rb.show()
                self.rubber_bands.append(rb)
            except Exception as e:
                print(f"Erro ao desenhar RubberBand: {e}")

        if canvas:
            canvas.refresh()

    def zoom_to_geometry(self, geom, ref_layer=None, scale_factor=1.5, parent_fid=None):
        if not geom or geom.isEmpty():
            return

        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if not canvas:
            return

        canvas_crs = canvas.mapSettings().destinationCrs() if canvas.mapSettings() else None
        g_target = QgsGeometry(geom)

        src_crs = None
        if ref_layer and hasattr(ref_layer, 'crs') and ref_layer.crs().isValid():
            src_crs = ref_layer.crs()
        elif self.current_layer_a and hasattr(self.current_layer_a, 'crs') and self.current_layer_a.crs().isValid():
            src_crs = self.current_layer_a.crs()

        if src_crs and src_crs.isValid() and canvas_crs and canvas_crs.isValid() and src_crs != canvas_crs:
            try:
                xform = QgsCoordinateTransform(src_crs, canvas_crs, QgsProject.instance().transformContext())
                g_target.transform(xform)
            except Exception as e:
                print(f"Erro na transformação de CRS para zoom: {e}")

        rect = g_target.boundingBox()
        if rect is None or rect.isNull():
            return

        center = rect.center()

        # Determinar rigorosamente se as coordenadas do ponto central estão em graus (Geográfica) ou metros (Projetada)
        is_deg = (abs(center.x()) <= 360.0 and abs(center.y()) <= 90.0)

        # Tamanho de janela inteligente base para pontos (Dangles, Pseudo-Nós, Cruzamentos)
        if is_deg:
            target_span = 0.0006  # ~65 metros em graus
        else:
            target_span = 40.0    # 40 metros em coordenadas de projeção (UTM)

        # Se tivermos a feição mãe (parent_fid), adaptamos a janela ao tamanho real da linha
        if parent_fid is not None and ref_layer and hasattr(ref_layer, 'getFeature'):
            try:
                p_feat = ref_layer.getFeature(parent_fid)
                if p_feat and p_feat.isValid():
                    p_geom = QgsGeometry(p_feat.geometry())
                    if src_crs and src_crs.isValid() and canvas_crs and canvas_crs.isValid() and src_crs != canvas_crs:
                        try:
                            xform = QgsCoordinateTransform(src_crs, canvas_crs, QgsProject.instance().transformContext())
                            p_geom.transform(xform)
                        except Exception as _exc:
                            _ignore_exc(_exc)
                    p_len = p_geom.length()
                    if is_deg:
                        target_span = min(0.003, max(0.0004, p_len * 0.4))
                    else:
                        target_span = min(150.0, max(30.0, p_len * 0.4))
            except Exception as e:
                print(f"Erro ao obter dimensão da linha mãe: {e}")

        w_current = rect.width()
        h_current = rect.height()

        if w_current < target_span or h_current < target_span:
            w_new = max(w_current, target_span)
            h_new = max(h_current, target_span)
            rect = QgsRectangle(
                center.x() - w_new / 2.0,
                center.y() - h_new / 2.0,
                center.x() + w_new / 2.0,
                center.y() + h_new / 2.0
            )
        else:
            rect.scale(scale_factor)

        canvas.setExtent(rect)
        try:
            canvas.zoomToFeatureExtent(rect)
        except Exception as _exc:
            _ignore_exc(_exc)
        canvas.refresh()

    
    def on_map_selection_changed(self):
        try:
            if not is_valid_qgis_obj(getattr(self, 'current_layer_a', None)):
                return
            selected_fids = set(self.current_layer_a.selectedFeatureIds())
            if not selected_fids or not hasattr(self, 'filtered_errors') or not self.filtered_errors:
                return

            self.table.blockSignals(True)
            self.table.clearSelection()

            first_match_row = -1
            for row, err in enumerate(self.filtered_errors):
                if not err or self.is_error_fixed(err):
                    continue
                f1_id = err.get('f1_id')
                f2_id = err.get('f2_id')
                if (f1_id is not None and f1_id in selected_fids) or (f2_id is not None and f2_id in selected_fids):
                    self.select_table_rows([row], scrollTo=False)
                    if first_match_row < 0:
                        first_match_row = row

            if first_match_row >= 0:
                item = self.table.item(first_match_row, 0)
                if item:
                    self.table.scrollToItem(item)

            self.table.blockSignals(False)
        except Exception as e:
            print(f"Notice: Map selection sync skipped: {e}")
    def toggle_polygon_picker_tool(self, checked):
        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if not canvas:
            return

        if checked:
            if not hasattr(self, 'polygon_picker_tool') or not self.polygon_picker_tool:
                self.polygon_picker_tool = ErrorPolygonPickerMapTool(canvas, self.select_errors_in_polygon)
            canvas.setMapTool(self.polygon_picker_tool)
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("🔺 Select Errors by Polygon Active: Left-click points on map to draw polygon, Right-click to finish.")
        else:
            if hasattr(canvas, 'unsetMapTool') and hasattr(self, 'polygon_picker_tool') and self.polygon_picker_tool:
                canvas.unsetMapTool(self.polygon_picker_tool)
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("Polygon selection tool deactivated.")

    def select_errors_in_polygon(self, poly_geom):
        if not hasattr(self, 'filtered_errors') or not self.filtered_errors or not poly_geom or poly_geom.isEmpty():
            return

        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        ref_layer = getattr(self, 'current_layer_a', None)
        poly_geom_layer = QgsGeometry(poly_geom)

        if canvas and is_valid_qgis_obj(ref_layer):
            canvas_crs = canvas.mapSettings().destinationCrs()
            layer_crs = ref_layer.crs()
            if canvas_crs.isValid() and layer_crs.isValid() and canvas_crs.authid() != layer_crs.authid():
                try:
                    xform = QgsCoordinateTransform(canvas_crs, layer_crs, QgsProject.instance())
                    poly_geom_layer.transform(xform)
                except Exception as ex_tf:
                    print(f"Coordinate transform exception: {ex_tf}")

        matching_rows = []
        for idx, err in enumerate(self.filtered_errors):
            if not err or self.is_error_fixed(err):
                continue
            err_g = err.get('geom')
            if not err_g or err_g.isEmpty():
                continue

            if poly_geom_layer.intersects(err_g) or poly_geom_layer.contains(err_g):
                matching_rows.append(idx)

        if matching_rows:
            self._ignore_map_selection_signal = True
            self.select_table_rows(matching_rows)
            self._ignore_map_selection_signal = False

            self.on_select_error()
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText(f"🔺 Selected {len(matching_rows)} topological error(s) inside polygon area.")
        else:
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("⚠️ No topological errors found inside the drawn polygon.")

    def select_error_at_point(self, click_pt):
        if not hasattr(self, 'filtered_errors') or not self.filtered_errors:
            return

        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if not canvas:
            return

        click_geom = QgsGeometry.fromPointXY(click_pt)
        mu_per_px = canvas.mapUnitsPerPixel()
        search_radius = mu_per_px * 20.0  # 20 pixel click tolerance radius

        best_err_idx = -1
        min_dist = 999999999.0

        for idx, err in enumerate(self.filtered_errors):
            if not err or self.is_error_fixed(err):
                continue
            err_g = err.get('geom')
            if not err_g or err_g.isEmpty():
                continue

            d = click_geom.distance(err_g)
            if d <= search_radius and d < min_dist:
                min_dist = d
                best_err_idx = idx

        if best_err_idx >= 0:
            self.select_table_rows([best_err_idx])

            self.on_select_error()
            if hasattr(self, 'lbl_status') and self.lbl_status:
                err_found = self.filtered_errors[best_err_idx]
                self.lbl_status.setText(f"🎯 Selected Error ID {err_found.get('id')}: {err_found.get('type')} on Map")
        else:
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("⚠️ No topological error marker found at click location.")

    
    def select_table_rows(self, row_indices, scrollTo=True):
        if not hasattr(self, 'table') or not self.table:
            return
        self.table.blockSignals(True)
        self.table.clearSelection()

        if row_indices:
            try:
                from qgis.PyQt.QtCore import QItemSelection, QItemSelectionModel, QModelIndex

                cols = self.table.columnCount()
                model = self.table.model()
                selection = QItemSelection()
                valid_rows = [r for r in row_indices if 0 <= r < self.table.rowCount()]
                
                for r in valid_rows:
                    top_left = model.index(r, 0)
                    bottom_right = model.index(r, cols - 1)
                    selection.select(top_left, bottom_right)

                self.table.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)

                if scrollTo and valid_rows:
                    first_r = min(valid_rows)
                    first_item = self.table.item(first_r, 0)
                    if first_item:
                        self.table.scrollToItem(first_item, QAbstractItemView.ScrollHint.PositionAtCenter)
            except Exception as e:
                print(f"Error in select_table_rows: {e}")

        self.table.blockSignals(False)


    def on_select_error(self):
        try:
            selected_row_indices = set(item.row() for item in self.table.selectedItems()) if (hasattr(self, 'table') and self.table) else set()
            if not (hasattr(self, 'chk_show_only_selected') and self.chk_show_only_selected.isChecked()):
                self.selected_err_ids = set()
                for r in selected_row_indices:
                    if 0 <= r < len(self.filtered_errors):
                        e = self.filtered_errors[r]
                        if e and e.get('id'):
                            self.selected_err_ids.add(e['id'])
            if not selected_row_indices and hasattr(self, 'table') and self.table:
                curr_r = self.table.currentRow()
                if curr_r >= 0:
                    selected_row_indices = {curr_r}

            if not selected_row_indices or not hasattr(self, 'filtered_errors'):
                return

            canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
            if not canvas:
                return

            self.clear_all_rubber_bands()
            self.update_map_highlights()

            if not self.chk_highlight.isChecked():
                return

            ref_layer = getattr(self, 'current_layer_a', None)
            if not is_valid_qgis_obj(ref_layer):
                return

            selected_geoms = []

            for row in selected_row_indices:
                if row < 0 or row >= len(self.filtered_errors):
                    continue
                err = self.filtered_errors[row]
                if not err or self.is_error_fixed(err):
                    continue

                geom = err.get('geom')
                if not geom or geom.isEmpty():
                    continue

                selected_geoms.append(geom)
                err_layer = err.get('layer_a', ref_layer)
                if not err_layer:
                    err_layer = ref_layer

                f1_id = err.get('f1_id')
                err_type = str(err.get('type', ''))
                cat_key = self.get_normalized_category(err)

                wkb_type = geom.wkbType()
                geom_type = QgsWkbTypes.geometryType(wkb_type)

                if cat_key == 'redundant_vertices':
                    feat = err_layer.getFeature(f1_id) if (f1_id is not None and err_layer and hasattr(err_layer, 'getFeature')) else None
                    g_feat = feat.geometry() if (feat and feat.isValid()) else geom

                    red_pts, _ = self.classify_feature_vertices(g_feat, fid=f1_id, other_nodes_dict=getattr(self, 'node_to_fids', {}))
                    if red_pts:
                        rb_red = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PointGeometry)
                        rb_red.setIcon(QgsRubberBand.IconType.ICON_FULL_DIAMOND)
                        rb_red.setIconSize(12)
                        rb_red.setColor(QColor(255, 255, 0, 255))
                        rb_red.setFillColor(QColor(255, 255, 0, 255))
                        multi_red = QgsGeometry.fromMultiPointXY([QgsPointXY(p[0], p[1]) for p in red_pts])
                        rb_red.setToGeometry(multi_red, err_layer)
                        rb_red.show()
                        if not hasattr(self, 'selection_rubber_bands'):
                            self.selection_rubber_bands = []
                        self.selection_rubber_bands.append(rb_red)

                elif geom_type == QgsWkbTypes.GeometryType.PointGeometry:
                    rb_pt = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PointGeometry)
                    rb_pt.setIcon(QgsRubberBand.IconType.ICON_FULL_DIAMOND)
                    rb_pt.setIconSize(12)
                    if cat_key == 'dangle' or "dangle" in err_type.lower() or "ponta" in err_type.lower():
                        # CASTANHO / BROWN for SELECTED Dangles (differentiates from unselected gold dangles)
                        rb_pt.setColor(QColor(139, 69, 19, 255))
                        rb_pt.setFillColor(QColor(139, 69, 19, 255))
                    else:
                        rb_pt.setColor(QColor(255, 255, 0, 255))
                        rb_pt.setFillColor(QColor(255, 255, 0, 255))
                    rb_pt.setToGeometry(geom, err_layer)
                    rb_pt.show()
                    if not hasattr(self, 'selection_rubber_bands'):
                        self.selection_rubber_bands = []
                    self.selection_rubber_bands.append(rb_pt)

                elif geom_type == QgsWkbTypes.GeometryType.LineGeometry:
                    rb_line = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.LineGeometry)
                    rb_line.setWidth(3)
                    rb_line.setColor(QColor(255, 255, 0, 255))
                    rb_line.setToGeometry(geom, err_layer)
                    rb_line.show()
                    if not hasattr(self, 'selection_rubber_bands'):
                        self.selection_rubber_bands = []
                    self.selection_rubber_bands.append(rb_line)

                else: # PolygonGeometry
                    rb_poly = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
                    rb_poly.setWidth(2)
                    rb_poly.setColor(QColor(255, 255, 0, 255))
                    rb_poly.setFillColor(QColor(255, 255, 0, 180))
                    rb_poly.setToGeometry(geom, err_layer)
                    rb_poly.show()
                    if not hasattr(self, 'selection_rubber_bands'):
                        self.selection_rubber_bands = []
                    self.selection_rubber_bands.append(rb_poly)

            if selected_geoms:
                comb_bbox = QgsRectangle()
                for g in selected_geoms:
                    if comb_bbox.isEmpty():
                        comb_bbox = QgsRectangle(g.boundingBox())
                    else:
                        comb_bbox.combineExtentWith(g.boundingBox())
                if not comb_bbox.isEmpty():
                    comb_geom = QgsGeometry.fromRect(comb_bbox)
                    self.zoom_to_geometry(comb_geom, ref_layer=ref_layer, scale_factor=1.5)

            if canvas:
                canvas.refresh()

        except Exception as e:
            print(f"Error in on_select_error: {e}")

    def on_cell_clicked_error(self, row, col):
        try:
            if 0 <= row < len(self.filtered_errors):
                err = self.filtered_errors[row]
                if err and err.get('geom'):
                    ref_layer = err.get('layer_a', getattr(self, 'current_layer_a', None))
                    f1_id = err.get('f1_id')
                    self.zoom_to_geometry(err['geom'], ref_layer=ref_layer, scale_factor=1.5, parent_fid=f1_id)
        except Exception as e:
            print(f"Error on cell clicked zoom: {e}")


    def open_context_menu(self, position):
        index = self.table.indexAt(position)
        if not index or not index.isValid():
            return
        row = index.row()
        if row < 0 or row >= len(self.filtered_errors):
            return

        selected_row_indices = set(item.row() for item in self.table.selectedItems()) if (hasattr(self, 'table') and self.table) else set()
        if row not in selected_row_indices:
            selected_row_indices = {row}
            self.select_table_rows([row], scrollTo=False)

        global_pos = self.table.viewport().mapToGlobal(position)

        if len(selected_row_indices) <= 1:
            err = self.filtered_errors[row]
            self.show_error_resolution_menu(err, global_pos)
        else:
            self.show_group_error_resolution_menu(selected_row_indices, global_pos)


    def show_group_error_resolution_menu(self, selected_row_indices, global_pos):
        selected_errors = [self.filtered_errors[r] for r in selected_row_indices if 0 <= r < len(self.filtered_errors) and not self.is_error_fixed(self.filtered_errors[r])]
        if not selected_errors:
            return

        menu = QMenu()
        cats = set(self.get_normalized_category(e) for e in selected_errors)
        n_sel = len(selected_errors)

        if len(cats) == 1:
            cat = list(cats)[0]
            if cat == 'dangle':
                act_extend = menu.addAction(f'📐 1. Group Extend: Extend {n_sel} Selected Dangle(s) to Target Lines')
                act_snap = menu.addAction(f'🧲 2. Group Snap: Snap {n_sel} Selected Dangle(s) to Nearest Nodes')
                act_trim = menu.addAction(f'✂️ 3. Group Trim: Trim {n_sel} Selected Overshoot Dangle(s)')
                act_exception = menu.addAction(f'⚠️ 4. Mark {n_sel} Selected Dangle(s) as Allowed Exceptions')

                action = menu.exec(global_pos)
                if action == act_extend:
                    fixed_cnt = 0
                    for e in selected_errors:
                        if self.fix_dangle_extend(e, show_popup=False, refresh_ui=False):
                            fixed_cnt += 1
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Group Extend Completed", f"📐 Successfully extended {fixed_cnt} of {n_sel} selected dangle(s) to target lines!")

                elif action == act_snap:
                    fixed_cnt = 0
                    for e in selected_errors:
                        if self.fix_dangle_snap(e, show_popup=False, refresh_ui=False):
                            fixed_cnt += 1
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Group Snap Completed", f"🧲 Successfully snapped {fixed_cnt} of {n_sel} selected dangle(s) to nearest nodes!")

                elif action == act_trim:
                    fixed_cnt = 0
                    for e in selected_errors:
                        if self.fix_dangle_trim(e, show_popup=False, refresh_ui=False):
                            fixed_cnt += 1
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Group Trim Completed", f"✂️ Successfully trimmed {fixed_cnt} of {n_sel} selected dangle(s) at intersections!")

                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} selected dangle(s) as allowed exceptions!")

            elif cat == 'invalid_geometry':
                act_fix = menu.addAction(f'🛠️ Fix {n_sel} Selected Invalid Geometries (makeValid)')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Items as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_fix:
                    self.batch_fix_invalid_geometries()
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} item(s) as allowed exceptions!")

            elif cat == 'duplicate':
                act_rem = menu.addAction(f'⚡ Remove {n_sel} Selected Duplicate Features (Auto-Merge Attributes)')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Duplicates as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_rem:
                    self.batch_fix_duplicates()
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} duplicate(s) as allowed exceptions!")

            elif cat == 'pseudo_node':
                act_dissolve = menu.addAction(f'🔗 Dissolve {n_sel} Selected Pseudo-Node(s)')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Pseudo-Nodes as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_dissolve:
                    self.batch_fix_pseudo_nodes(target_errors=selected_errors, show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} pseudo-node(s) as allowed exceptions!")

            elif cat == 'redundant_vertices':
                act_clean = menu.addAction(f'⚡ Clean Redundant Vertices on {n_sel} Selected Features')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Items as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_clean:
                    self.batch_fix_collinear_vertices(target_errors=selected_errors, show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} feature(s) as allowed exceptions!")

            elif cat == 'multipart':
                act_split = menu.addAction(f'🧩 Split {n_sel} Selected Multi-Part Feature(s) into Singlepart')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Items as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_split:
                    self.batch_fix_multipart(target_errors=selected_errors, show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} item(s) as allowed exceptions!")

            elif cat == 'line_crossing':
                act_node = menu.addAction(f'📍 Insert Crossing Nodes on {n_sel} Selected Intersections')
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Crossing(s) as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_node:
                    self.batch_fix_line_crossings(target_errors=selected_errors, show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} crossing(s) as allowed exceptions!")

            elif cat == 'gap':
                act_merge_same = menu.addAction(f'👆 1. Group Merge: Merge {n_sel} Selected Gap(s) with Same Selected Polygon')
                act_merge_longest = menu.addAction(f'🔗 2. Group Merge: Merge {n_sel} Selected Gap(s) with Longest Boundary Neighbor')
                act_new = menu.addAction(f'➕ 3. Group Fill: Create New Feature(s) from {n_sel} Selected Gap(s)')
                act_exception = menu.addAction(f'⚠️ 4. Mark {n_sel} Selected Gap(s) as Allowed Exceptions')

                action = menu.exec(global_pos)
                if action == act_merge_same:
                    self.batch_fix_gaps(target_errors=selected_errors, mode='merge_selected', show_confirm=True)
                elif action == act_merge_longest:
                    self.batch_fix_gaps(target_errors=selected_errors, mode='merge_longest', show_confirm=True)
                elif action == act_new:
                    self.batch_fix_gaps(target_errors=selected_errors, mode='create_feature', show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} gap(s) as allowed exceptions!")

            elif cat == 'overlap':
                act_sub_same = menu.addAction(f'✂️ 1. Group Subtract: Subtract {n_sel} Selected Overlap(s) from Same Selected Polygon')
                act_merge_same = menu.addAction(f'🔗 2. Group Merge: Merge {n_sel} Selected Overlap(s) into Same Selected Polygon')
                act_new_poly = menu.addAction(f'➕ 3. Group Create: Create Independent Feature(s) from {n_sel} Selected Overlap(s)')
                act_exception = menu.addAction(f'⚠️ 4. Mark {n_sel} Selected Overlap(s) as Allowed Exceptions')

                action = menu.exec(global_pos)
                if action == act_sub_same:
                    self.batch_fix_overlaps(target_errors=selected_errors, mode='subtract', show_confirm=True)
                elif action == act_merge_same:
                    self.batch_fix_overlaps(target_errors=selected_errors, mode='merge', show_confirm=True)
                elif action == act_new_poly:
                    self.batch_fix_overlaps(target_errors=selected_errors, mode='create_feature', show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} overlap(s) as allowed exceptions!")

            elif cat in ['coincident_with', 'covered_by_line', 'covered_by_endpoint', 'inside_polygon']:
                if cat == 'inside_polygon':
                    act_snap = menu.addAction(f'📍 1. Group Move: Move {n_sel} Selected Point(s) Inside Nearest Polygon')
                elif cat == 'coincident_with':
                    act_snap = menu.addAction(f'🧲 1. Group Snap: Snap {n_sel} Selected Point(s) to Layer B Point')
                elif cat == 'covered_by_line':
                    act_snap = menu.addAction(f'🧲 1. Group Snap: Snap {n_sel} Selected Point(s) to Layer B Line')
                else:
                    act_snap = menu.addAction(f'🧲 1. Group Snap: Snap {n_sel} Selected Point(s) to Line Endpoint')
                act_del = menu.addAction(f'🗑️ 2. Group Delete: Delete {n_sel} Selected Point(s)')
                act_exception = menu.addAction(f'⚠️ 3. Mark {n_sel} Selected Point(s) as Allowed Exceptions')

                action = menu.exec(global_pos)
                if action == act_snap:
                    self.batch_fix_point_snap(target_errors=selected_errors, show_confirm=True)
                elif action == act_del:
                    self.batch_fix_point_delete(target_errors=selected_errors, show_confirm=True)
                elif action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} point(s) as allowed exceptions!")

            else:
                act_exception = menu.addAction(f'⚠️ Mark {n_sel} Selected Issues as Allowed Exceptions')
                action = menu.exec(global_pos)
                if action == act_exception:
                    for e in selected_errors:
                        self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                    QMessageBox.information(None, "Success", f"Successfully marked {n_sel} issue(s) as allowed exceptions!")

        else:
            # Mixed categories selected
            act_exception = menu.addAction(f'⚠️ Mark All {n_sel} Selected Issues (Mixed Categories) as Allowed Exceptions')
            action = menu.exec(global_pos)
            if action == act_exception:
                for e in selected_errors:
                    self.mark_as_exception(e, show_popup=False, refresh_ui=False)
                self.clear_all_rubber_bands()
                self.apply_error_filter()
                if self.iface and self.iface.mapCanvas():
                    self.iface.mapCanvas().refresh()
                QMessageBox.information(None, "Success", f"Successfully marked {n_sel} selected issue(s) as allowed exceptions!")

    def show_error_resolution_menu(self, err, global_pos):
        if not err:
            return

        menu = QMenu()
        cat = self.get_normalized_category(err)

        if self.is_error_fixed(err):
            act_revert = menu.addAction('↩️ Revert to Pending (Undo Resolution)')
            action = menu.exec(global_pos)
            if action == act_revert:
                self.revert_error(err)
            return

        if cat == 'gap':
            act_new = menu.addAction('➕ Fill Gap as New Feature (Polygon)')
            act_merge_longest = menu.addAction('🔗 Merge Gap with Neighbor Sharing Longest Boundary')
            act_merge_selected = menu.addAction('👆 Merge Gap with Selected Feature on Map')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_new:
                self.fix_gap_create_feature(err)
            elif action == act_merge_longest:
                self.fix_gap_merge_largest_boundary(err)
            elif action == act_merge_selected:
                self.fix_gap_merge_selected(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'overlap':
            act_sub_selected = menu.addAction('1. ✂️ Subtract Overlap from Selected Feature')
            act_merge_selected = menu.addAction('2. 🔗 Merge Overlap with Selected Feature')
            act_new_poly = menu.addAction('3. ➕ Create Independent Feature from Overlap')
            act_exception = menu.addAction('4. ⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_sub_selected:
                self.fix_overlap_subtract_selected(err)
            elif action == act_merge_selected:
                self.fix_overlap_merge_selected(err)
            elif action == act_new_poly:
                self.fix_overlap_create_feature(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'invalid_geometry':
            act_fix_inv = menu.addAction('🛠️ Fix Invalid Geometry (makeValid)')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_fix_inv:
                self.fix_invalid_geometry(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'dangle':
            act_snap = menu.addAction('🧲 1. Snap / Align Dangle Point (Enable Interactive Snap Tool)')
            act_trim = menu.addAction('✂️ 2. Trim (Cut Overshoot Line Segment at Intersection)')
            act_extend = menu.addAction('📐 3. Extend (Extend Undershoot Line to Target Line)')
            act_exception = menu.addAction('⚠️ 4. Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_snap:
                self.fix_dangle_snap(err)
            elif action == act_trim:
                self.fix_dangle_trim(err)
            elif action == act_extend:
                self.fix_dangle_extend(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'line_crossing':
            act_node = menu.addAction('📍 Insert Shared Intersection Node')
            act_split = menu.addAction('✂️ Split Lines at Intersection Point')
            act_fix_inv = menu.addAction('🛠️ Fix Invalid Geometry (makeValid)')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_node:
                self.fix_line_intersection_insert_node(err)
            elif action == act_split:
                self.fix_line_intersection_split(err)
            elif action == act_fix_inv:
                self.fix_invalid_geometry(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'pseudo_node':
            act_merge_pn = menu.addAction('🔗 Dissolve Lines at Pseudo-Node (Merge)')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_merge_pn:
                self.fix_pseudo_node_merge(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'duplicate':
            fid1 = err.get('f1_id')
            fid2 = err.get('f2_id')

            act_del_f2 = menu.addAction(f'👑 Keep FID {fid1} (Delete Duplicate FID {fid2})')
            act_del_f1 = menu.addAction(f'👑 Keep FID {fid2} (Delete Duplicate FID {fid1})')
            act_compare = menu.addAction(f'📋 Compare Attributes (FID {fid1} vs FID {fid2}) & Decide...')
            act_merge_attrs = menu.addAction(f'🔀 Merge Attributes into FID {fid1} & Delete FID {fid2}')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_del_f2:
                self.fix_duplicate_feature(err, fid_to_delete=fid2, fid_to_keep=fid1, merge_attrs=False)
            elif action == act_del_f1:
                self.fix_duplicate_feature(err, fid_to_delete=fid1, fid_to_keep=fid2, merge_attrs=False)
            elif action == act_compare:
                self.compare_and_fix_duplicate(err)
            elif action == act_merge_attrs:
                self.fix_duplicate_feature(err, fid_to_delete=fid2, fid_to_keep=fid1, merge_attrs=True)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'multipart':
            act_split = menu.addAction('🧩 Split into Singlepart Features')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_split:
                self.fix_multipart_feature(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat == 'redundant_vertices':
            act_clean_v = menu.addAction('⚡ Clean Redundant Collinear Vertices')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_clean_v:
                self.fix_collinear_vertices(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        elif cat in ['covered_by', 'overlap_with']:
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_exception:
                self.mark_as_exception(err)

        elif cat in ['coincident_with', 'covered_by_line', 'covered_by_endpoint', 'inside_polygon']:
            if cat == 'inside_polygon':
                act_snap = menu.addAction('📍 Move Point Inside Nearest Polygon (Layer B)')
            elif cat == 'coincident_with':
                act_snap = menu.addAction('🧲 Snap Point to Nearest Point (Layer B)')
            elif cat == 'covered_by_line':
                act_snap = menu.addAction('🧲 Snap Point to Nearest Line (Layer B)')
            else:
                act_snap = menu.addAction('🧲 Snap Point to Nearest Line Endpoint (Layer B)')
            act_del = menu.addAction('🗑️ Delete Point Feature')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_snap:
                self.fix_point_snap_to_target(err)
            elif action == act_del:
                self.fix_point_delete(err)
            elif action == act_exception:
                self.mark_as_exception(err)

        else:
            act_zoom = menu.addAction('🔍 Zoom to Error')
            act_exception = menu.addAction('⚠️ Mark as Allowed Exception')

            action = menu.exec(global_pos)
            if action == act_zoom:
                self.zoom_to_geometry(err.get('geom'), ref_layer=err.get('layer_a', self.current_layer_a))
            elif action == act_exception:
                self.mark_as_exception(err)

    def on_double_click_error(self, row, col):
        try:
            if row >= 0 and row < len(self.filtered_errors):
                err = self.filtered_errors[row]
                if err and err.get('geom'):
                    ref_layer = err.get('layer_a', self.current_layer_a)
                    f1_id = err.get('f1_id')
                    self.zoom_to_geometry(err['geom'], ref_layer=ref_layer, scale_factor=1.2, parent_fid=f1_id)
        except Exception as e:
            print(f"Erro no duplo clique: {e}")

    def mark_as_exception(self, err, action_applied="⚠️ Exceção Permitida", show_popup=True, refresh_ui=True):
        if not err:
            return
        err['status'] = 'Corrigido'
        err['action_applied'] = action_applied
        sig = self.get_err_sig(err)
        if hasattr(self, 'user_exceptions'):
            self.user_exceptions.add(sig)
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_exceptions.add(sig_rev)
        if hasattr(self, 'user_action_applied'):
            self.user_action_applied[sig] = action_applied
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_action_applied[sig_rev] = action_applied

        if refresh_ui:
            self.table.blockSignals(True)
            self.table.clearSelection()
            self.clear_all_rubber_bands()
            self.table.blockSignals(False)
            if self.current_layer_a:
                self.current_layer_a.triggerRepaint()
            if self.current_layer_b and self.current_layer_b != self.current_layer_a:
                self.current_layer_b.triggerRepaint()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()

        if show_popup:
            QMessageBox.information(None, "Topological Exception", f"Inconformity (ID {err['id']}) marked as allowed exception.")
    def safe_delete_feature(self, layer, fid):
        if not is_valid_qgis_obj(layer) or fid is None:
            return False
        try:
            if not layer.isEditable():
                layer.startEditing()
            res = layer.deleteFeature(int(fid))
            return res
        except Exception as e:
            print(f"safe_delete_feature warning for FID {fid}: {e}")
            return False

    def mark_as_fixed_batch(self, err, action_applied=None):
        if not err:
            return
        if not action_applied or action_applied in ["✅ Fixed", "Fixed", "Corrigido"]:
            action_applied = self.get_default_action_for_type(err)
        err['status'] = 'Corrigido'
        err['action_applied'] = action_applied
        sig = self.get_err_sig(err)
        if hasattr(self, 'user_fixed_signatures'):
            self.user_fixed_signatures.add(sig)
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_fixed_signatures.add(sig_rev)
        if hasattr(self, 'user_action_applied'):
            self.user_action_applied[sig] = action_applied
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_action_applied[sig_rev] = action_applied

    def mark_as_fixed(self, err, action_applied=None, show_popup=True, refresh_ui=True):
        if not err:
            return
        if not action_applied or action_applied in ["✅ Fixed", "Fixed", "Corrigido"]:
            action_applied = self.get_default_action_for_type(err)
        err['status'] = 'Corrigido'
        err['action_applied'] = action_applied
        sig = self.get_err_sig(err)
        if hasattr(self, 'user_fixed_signatures'):
            self.user_fixed_signatures.add(sig)
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_fixed_signatures.add(sig_rev)
        if hasattr(self, 'user_action_applied'):
            self.user_action_applied[sig] = action_applied
            if err.get('f1_id') is not None and err.get('f2_id') is not None:
                sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a'))
                self.user_action_applied[sig_rev] = action_applied

        if refresh_ui:
            self.table.blockSignals(True)
            self.table.clearSelection()
            self.clear_all_rubber_bands()
            self.table.blockSignals(False)
            if self.current_layer_a:
                self.current_layer_a.removeSelection()
                self.current_layer_a.triggerRepaint()
            if self.current_layer_b and self.current_layer_b != self.current_layer_a:
                self.current_layer_b.removeSelection()
                self.current_layer_b.triggerRepaint()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()

    def revert_error(self, err):
        try:
            sig = self.get_err_sig(err)
            sig_rev = self.get_err_sig(err.get('type'), err.get('f2_id'), err.get('f1_id'), err.get('geom'), err.get('layer_a')) if (err.get('f1_id') is not None and err.get('f2_id') is not None) else None
            
            if hasattr(self, 'user_exceptions'):
                self.user_exceptions.discard(sig)
                if sig_rev:
                    self.user_exceptions.discard(sig_rev)
            if hasattr(self, 'user_fixed_signatures'):
                self.user_fixed_signatures.discard(sig)
                if sig_rev:
                    self.user_fixed_signatures.discard(sig_rev)
            if hasattr(self, 'user_action_applied'):
                self.user_action_applied.pop(sig, None)
                if sig_rev:
                    self.user_action_applied.pop(sig_rev, None)

            err['status'] = 'Pendente'
            err['action_applied'] = ''

            # Restauração rigorosa da geometria e atributos originais do backup
            backup = err.get('_original_backup')
            if backup and 'features' in backup:
                layers_to_commit = set()
                for item in backup['features']:
                    lyr = item['layer']
                    fid = item['fid']
                    orig_g = item['geom']
                    orig_attrs = item['attrs']

                    if lyr and lyr.isValid() and orig_g and not orig_g.isEmpty():
                        if not lyr.isEditable():
                            lyr.startEditing()
                        layers_to_commit.add(lyr)

                        existing_f = lyr.getFeature(fid)
                        if existing_f and existing_f.isValid():
                            lyr.changeGeometry(fid, orig_g)
                            if orig_attrs:
                                for idx, val in enumerate(orig_attrs):
                                    lyr.changeAttributeValue(fid, idx, val)
                        else:
                            # Feição foi apagada (ex. merge ou remoção de duplicado) -> Recriar com FID e atributos originais!
                            new_f = QgsFeature(lyr.fields(), fid)
                            new_f.setGeometry(orig_g)
                            if orig_attrs:
                                new_f.setAttributes(orig_attrs)
                            lyr.addFeature(new_f)

                # Apagar quaisquer feições criadas durante a resolução
                created_items = err.get('_created_fids', [])
                for c_lyr, c_fid in created_items:
                    if c_lyr and c_lyr.isValid():
                        if not c_lyr.isEditable():
                            c_lyr.startEditing()
                        layers_to_commit.add(c_lyr)
                        self.safe_delete_feature(c_lyr, c_fid)

                for lyr in layers_to_commit:
                    lyr.commitChanges()

            self.table.blockSignals(True)
            self.table.clearSelection()
            self.clear_all_rubber_bands()
            self.table.blockSignals(False)

            if self.current_layer_a:
                self.current_layer_a.triggerRepaint()
            if self.current_layer_b and self.current_layer_b != self.current_layer_a:
                self.current_layer_b.triggerRepaint()

            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()

            QMessageBox.information(None, "Success", f"Inconformidade ID {err['id']} ({err.get('type')}) was successfully reverted to Pending.")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Failed to revert non-conformity: {e}")

    def export_audit_report(self):
        if not hasattr(self, 'all_errors') or not self.all_errors:
            QMessageBox.warning(None, "Warning", "No topological audit performed to export report.")
            return

        file_path, selected_filter = QFileDialog.getSaveFileName(
            None,
            "Export Topological Audit Report",
            "Relatorio_Qualidade_Topologica.html",
            "HTML Report (*.html);;CSV File (*.csv)"
        )

        if not file_path:
            return

        total_errs = len(self.all_errors)
        is_line = self.is_line_layer(self.current_layer_a) if self.current_layer_a else True

        # Obter apenas as regras efetivamente configuradas na Parte 1
        rules = TopologyRulesDialog.get_project_rules()
        configured_categories = []

        if rules:
            for r in rules:
                rt = r.get('rule_type', '')
                rt_lower = rt.lower()
                if 'dangle' in rt_lower or 'ponta solta' in rt_lower:
                    cat = "Ponta Solta (Dangle)"
                elif 'pseudo' in rt_lower:
                    cat = "Pseudo-Nó (Nó Desnecessário)"
                elif 'cruzamento' in rt_lower or 'inter-camadas' in rt_lower:
                    cat = "Cruzamento de Linhas sem Nó" if is_line else "Cruzamento Inter-camadas"
                elif 'duplicada' in rt_lower or 'coincidente' in rt_lower:
                    cat = "Linha Duplicada (Coincidente)" if is_line else "Feição Duplicada (Coincidente)"
                elif 'multi' in rt_lower:
                    cat = "Feição Multi-partes (MultiLineString)" if is_line else "Feição Multi-partes (MultiPolygon)"
                elif 'vértice' in rt_lower or 'colinear' in rt_lower or 'slivers' in rt_lower:
                    cat = "Vértices Redundantes / Colineares" if is_line else "Vértices Redundantes / Slivers"
                elif 'sobreposi' in rt_lower or 'overlap' in rt_lower:
                    cat = "Sobreposição (Overlap)"
                elif 'lacuna' in rt_lower or 'gap' in rt_lower:
                    cat = "Lacuna (Gap)"
                elif 'inválida' in rt_lower or 'ogc' in rt_lower:
                    cat = "Geometria Inválida (OGC)"
                elif 'coberto por' in rt_lower:
                    cat = "Não está coberto por camada secundária"
                elif 'sobrepor com' in rt_lower:
                    cat = "Não sobrepõe com camada secundária"
                else:
                    cat = rt

                if cat not in configured_categories:
                    configured_categories.append(cat)

        # Adicionar categorias das inconformidades efetivamente detetadas que eventualmente não estejam mapeadas
        for e in self.all_errors:
            raw_t = e.get('type', '')
            t = raw_t
            if 'Auto-interseção' in raw_t or 'Laço' in raw_t or 'Cruzamento' in raw_t:
                t = "Cruzamento de Linhas sem Nó" if is_line else "Geometria Inválida (OGC)"
            elif 'Dangle' in raw_t or 'Ponta Solta' in raw_t:
                t = "Ponta Solta (Dangle)"
            elif 'Pseudo-Nó' in raw_t:
                t = "Pseudo-Nó (Nó Desnecessário)"
            elif 'Duplicada' in raw_t:
                t = "Linha Duplicada (Coincidente)" if is_line else "Feição Duplicada (Coincidente)"
            elif 'Multi-partes' in raw_t:
                t = "Feição Multi-partes (MultiLineString)" if is_line else "Feição Multi-partes (MultiPolygon)"
            elif 'Vértices' in raw_t or 'Slivers' in raw_t:
                t = "Vértices Redundantes / Colineares" if is_line else "Vértices Redundantes / Slivers"
            elif 'Lacuna' in raw_t or 'Gap' in raw_t:
                t = "Lacuna (Gap)"
            elif 'Sobreposição' in raw_t or 'Overlap' in raw_t:
                t = "Sobreposição (Overlap)"
            elif 'Inválida' in raw_t:
                t = "Geometria Inválida (OGC)"

            if t not in configured_categories:
                configured_categories.append(t)

        type_counts = {cat: {'total': 0, 'fixed': 0, 'pend': 0} for cat in configured_categories}

        fixed_errs = 0
        pend_errs = 0

        for e in self.all_errors:
            raw_t = e.get('type', '')
            t = raw_t
            if 'Auto-interseção' in raw_t or 'Laço' in raw_t or 'Cruzamento' in raw_t:
                t = "Cruzamento de Linhas sem Nó" if is_line else "Geometria Inválida (OGC)"
            elif 'Dangle' in raw_t or 'Ponta Solta' in raw_t:
                t = "Ponta Solta (Dangle)"
            elif 'Pseudo-Nó' in raw_t:
                t = "Pseudo-Nó (Nó Desnecessário)"
            elif 'Duplicada' in raw_t:
                t = "Linha Duplicada (Coincidente)" if is_line else "Feição Duplicada (Coincidente)"
            elif 'Multi-partes' in raw_t:
                t = "Feição Multi-partes (MultiLineString)" if is_line else "Feição Multi-partes (MultiPolygon)"
            elif 'Vértices' in raw_t or 'Slivers' in raw_t:
                t = "Vértices Redundantes / Colineares" if is_line else "Vértices Redundantes / Slivers"
            elif 'Lacuna' in raw_t or 'Gap' in raw_t:
                t = "Lacuna (Gap)"
            elif 'Sobreposição' in raw_t or 'Overlap' in raw_t:
                t = "Sobreposição (Overlap)"
            elif 'Inválida' in raw_t:
                t = "Geometria Inválida (OGC)"

            if t not in type_counts:
                type_counts[t] = {'total': 0, 'fixed': 0, 'pend': 0}

            type_counts[t]['total'] += 1

            st_val = e.get('status', 'Pendente')
            sig = (raw_t, e.get('f1_id'), e.get('f2_id'))
            sig_rev = (raw_t, e.get('f2_id'), e.get('f1_id'))
            is_fixed_e = (
                st_val in ['Corrigido', 'Exceção']
                or (hasattr(self, 'user_fixed_signatures') and (sig in self.user_fixed_signatures or sig_rev in self.user_fixed_signatures))
                or (hasattr(self, 'user_exceptions') and (sig in self.user_exceptions or sig_rev in self.user_exceptions))
            )

            if is_fixed_e:
                type_counts[t]['fixed'] += 1
                fixed_errs += 1
            else:
                type_counts[t]['pend'] += 1
                pend_errs += 1

        layer_a_name = self.current_layer_a.name() if self.current_layer_a else "Not specified"
        layer_a_name_html = html.escape(str(layer_a_name))
        layer_b_name = html.escape(self.current_layer_b.name()) if (self.current_layer_b and self.current_layer_b != self.current_layer_a) else "N/A"
        crs_name = self.current_layer_a.crs().authid() if (self.current_layer_a and hasattr(self.current_layer_a, 'crs')) else "Unknown"
        crs_name_html = html.escape(str(crs_name))
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        conf_rate_global = (fixed_errs / total_errs * 100.0) if total_errs > 0 else 100.0

        if file_path.endswith('.csv'):
            try:
                import csv
                with open(file_path, 'w', newline='', encoding='utf-8-sig') as f:
                    writer = csv.writer(f, delimiter=';')
                    writer.writerow(['=== TOPOLOGICAL QUALITY CONTROL REPORT ==='])
                    writer.writerow(['Audited_Layer', layer_a_name])
                    writer.writerow(['CRS', crs_name])
                    writer.writerow(['Date_Time', now_str])
                    writer.writerow(['Global_Compliance_Rate', f"{conf_rate_global:.1f}%"])
                    writer.writerow([])
                    writer.writerow(['=== SUMMARY AND COMPLIANCE RATE BY ERROR TYPE ==='])
                    writer.writerow(['Inconformity_Type', 'Total_Detected', 'Resolved', 'Pending', 'Compliance_Rate_Pct'])
                    for t, c in type_counts.items():
                        tot_c = c['total']
                        res_c = c['fixed']
                        pend_c = c['pend']
                        rate_type = (res_c / tot_c * 100.0) if tot_c > 0 else 100.0
                        writer.writerow([t, tot_c, res_c, pend_c, f"{rate_type:.1f}%"])
                    writer.writerow([])
                    writer.writerow(['=== DETAILED INCONFORMITY LOG ==='])
                    writer.writerow(['ID', 'Inconformity_Type', 'Dimension', 'Status', 'Applied_Action'])
                    for e in self.all_errors:
                        st_val = e.get('status', 'Pendente')
                        sig = (e.get('type'), e.get('f1_id'), e.get('f2_id'))
                        sig_rev = (e.get('type'), e.get('f2_id'), e.get('f1_id'))
                        is_fixed_e = (
                            st_val in ['Corrigido', 'Exceção']
                            or (hasattr(self, 'user_fixed_signatures') and (sig in self.user_fixed_signatures or sig_rev in self.user_fixed_signatures))
                            or (hasattr(self, 'user_exceptions') and (sig in self.user_exceptions or sig_rev in self.user_exceptions))
                        )
                        st_str = "Corrigido" if is_fixed_e else "Pendente"
                        if is_fixed_e:
                            act_s = e.get('action_applied', '')
                            if not act_s or act_s == '-':
                                act_s = self.get_err_action_applied(e.get('type'), e.get('f1_id'), e.get('f2_id'))
                            if not act_s or act_s == '-':
                                act_s = self.get_default_action_for_type(e.get('type'))
                        else:
                            act_s = "-"
                        writer.writerow([e['id'], e['type'], f"{e['area']:.6f}", st_str, act_s])
                QMessageBox.information(None, "Success", f"CSV report successfully exported to:\n{file_path}")
            except Exception as ex:
                QMessageBox.critical(None, "Error", f"Failed to export CSV: {ex}")
        else:
            try:
                type_rows_html = ""
                for t, c in type_counts.items():
                    tot_c = c['total']
                    res_c = c['fixed']
                    pend_c = c['pend']
                    rate_type = (res_c / tot_c * 100.0) if tot_c > 0 else 100.0

                    if rate_type == 100.0:
                        rate_badge = f"<b style='color:#27ae60;'>{rate_type:.1f}%</b>"
                    elif rate_type >= 50.0:
                        rate_badge = f"<b style='color:#e67e22;'>{rate_type:.1f}%</b>"
                    else:
                        rate_badge = f"<b style='color:#c0392b;'>{rate_type:.1f}%</b>"

                    type_rows_html += f"<tr><td><b>{html.escape(str(t))}</b></td><td>{tot_c}</td><td><span style='color:#27ae60; font-weight:bold;'>{res_c}</span></td><td><span style='color:#c0392b;'>{pend_c}</span></td><td>{rate_badge}</td></tr>"

                table_rows_html = ""
                for e in self.all_errors:
                    st_val = e.get('status', 'Pendente')
                    sig = (e.get('type'), e.get('f1_id'), e.get('f2_id'))
                    sig_rev = (e.get('type'), e.get('f2_id'), e.get('f1_id'))
                    is_fixed_e = (
                        st_val in ['Corrigido', 'Exceção']
                        or (hasattr(self, 'user_fixed_signatures') and (sig in self.user_fixed_signatures or sig_rev in self.user_fixed_signatures))
                        or (hasattr(self, 'user_exceptions') and (sig in self.user_exceptions or sig_rev in self.user_exceptions))
                    )

                    if is_fixed_e:
                        st_badge = "<span style='background-color:#e6ffe6; color:#008000; padding:3px 8px; border-radius:4px; font-weight:bold;'>✅ Corrigido</span>"
                        act_s = e.get('action_applied', '')
                        if not act_s or act_s == '-':
                            act_s = self.get_err_action_applied(e.get('type'), e.get('f1_id'), e.get('f2_id'))
                        if not act_s or act_s == '-':
                            act_s = self.get_default_action_for_type(e.get('type'))
                    else:
                        st_badge = "<span style='background-color:#ffe6e6; color:#cc0000; padding:3px 8px; border-radius:4px; font-weight:bold;'>❌ Pendente</span>"
                        act_s = "-"

                    dim_unit = "m" if is_line else "m²"
                    table_rows_html += f"<tr><td>{e['id']}</td><td><b>{html.escape(str(e['type']))}</b></td><td>{e['area']:.4f} {dim_unit}</td><td>{st_badge}</td><td><b>{html.escape(str(act_s))}</b></td></tr>"

                html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Topological Quality Control Report - QGIS Topology Checker & Fixer</title>
<style>
    body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 30px; background-color: #f8f9fa; color: #333; }}
    .header {{ background: linear-gradient(135deg, #1e3c72 0%, #2a5298 100%); color: white; padding: 25px; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); margin-bottom: 25px; }}
    .header h1 {{ margin: 0 0 10px 0; font-size: 24px; }}
    .header p {{ margin: 3px 0; font-size: 14px; opacity: 0.9; }}
    .summary-cards {{ display: flex; gap: 15px; margin-bottom: 25px; }}
    .card {{ flex: 1; background: white; padding: 18px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.05); border-left: 5px solid #2a5298; text-align: center; }}
    .card.fixed {{ border-left-color: #27ae60; }}
    .card.pend {{ border-left-color: #c0392b; }}
    .card.rate {{ border-left-color: #f39c12; }}
    .card-title {{ font-size: 12px; color: #666; text-transform: uppercase; font-weight: bold; margin-bottom: 5px; }}
    .card-value {{ font-size: 26px; font-weight: bold; color: #2c3e50; }}
    .section-title {{ font-size: 18px; font-weight: bold; color: #1e3c72; margin-top: 30px; margin-bottom: 12px; border-bottom: 2px solid #2a5298; padding-bottom: 5px; }}
    table {{ width: 100%; border-collapse: collapse; background: white; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 4px rgba(0,0,0,0.05); margin-bottom: 25px; }}
    th, td {{ padding: 12px 15px; text-align: left; border-bottom: 1px solid #edf2f7; font-size: 13px; }}
    th {{ background-color: #2a5298; color: white; font-weight: 600; text-transform: uppercase; font-size: 12px; letter-spacing: 0.5px; }}
    tr:hover {{ background-color: #f1f5f9; }}
    .footer {{ text-align: center; font-size: 12px; color: #7f8c8d; margin-top: 40px; padding-top: 15px; border-top: 1px solid #e2e8f0; }}
</style>
</head>
<body>

<div class="header">
    <h1>📄 Topological and Geometric Quality Control Report</h1>
    <p><b>Audited Layer:</b> {layer_a_name_html} | <b>Secondary Layer:</b> {layer_b_name}</p>
    <p><b>Coordinate Reference System (CRS):</b> {crs_name_html} | <b>Audit Date/Time:</b> {now_str}</p>
</div>

<div class="summary-cards">
    <div class="card">
        <div class="card-title">Total Inconformities</div>
        <div class="card-value">{total_errs}</div>
    </div>
    <div class="card fixed">
        <div class="card-title">Erros Resolved</div>
        <div class="card-value" style="color: #27ae60;">{fixed_errs}</div>
    </div>
    <div class="card pend">
        <div class="card-title">Erros Pending</div>
        <div class="card-value" style="color: #c0392b;">{pend_errs}</div>
    </div>
    <div class="card rate">
        <div class="card-title">Global Compliance Rate</div>
        <div class="card-value" style="color: #f39c12;">{conf_rate_global:.1f}%</div>
    </div>
</div>

<div class="section-title">📊 Summary & Compliance Rate by Error Type</div>
<table>
    <thead>
        <tr>
            <th>Topological Inconformity Type</th>
            <th>Total Detected</th>
            <th>Resolved</th>
            <th>Pending</th>
            <th>Compliance Rate (%)</th>
        </tr>
    </thead>
    <tbody>
        {type_rows_html}
    </tbody>
</table>

<div class="section-title">📋 Detailed Non-Conformity & Resolution Log</div>
<table>
    <thead>
        <tr>
            <th>ID</th>
            <th>Inconformity Type</th>
            <th>Dimension</th>
            <th>Status</th>
            <th>Action / Resolution Applied</th>
        </tr>
    </thead>
    <tbody>
        {table_rows_html}
    </tbody>
</table>

<div class="footer">
    <p>Automatically generated by <b>Topology Checker & Fixer (v1.07)</b> para QGIS | Autor: Alex J. B. Andrade</p>
</div>

</body>
</html>"""

                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(html_doc)

                QMessageBox.information(None, "Success", f"HTML Topological Quality Report successfully exported to:\n{file_path}")
            except Exception as ex:
                QMessageBox.critical(None, "Error", f"Failed to export HTML: {ex}")

    def clean_duplicate_points_xy(self, pts, eps=1e-6):
        res = []
        for p in pts:
            if not res:
                res.append(p)
            else:
                last = res[-1]
                if math.hypot(p[0] - last[0], p[1] - last[1]) > eps:
                    res.append(p)
        return res

    def trim_polyline_at_point(self, polyline_pts, p_target, dangle_at_end=True):
        best_seg_idx = 0
        min_dist_to_seg = 999999.0
        
        for i in range(len(polyline_pts) - 1):
            p1 = polyline_pts[i]
            p2 = polyline_pts[i+1]
            dx = p2[0] - p1[0]
            dy = p2[1] - p1[1]
            length_sq = dx*dx + dy*dy
            if length_sq < 1e-12:
                t = 0.0
            else:
                t = max(0.0, min(1.0, ((p_target[0] - p1[0])*dx + (p_target[1] - p1[1])*dy) / length_sq))
            proj_x = p1[0] + t * dx
            proj_y = p1[1] + t * dy
            dist = math.hypot(p_target[0] - proj_x, p_target[1] - proj_y)
            if dist < min_dist_to_seg:
                min_dist_to_seg = dist
                best_seg_idx = i
                
        if dangle_at_end:
            raw = polyline_pts[:best_seg_idx + 1] + [p_target]
        else:
            raw = [p_target] + polyline_pts[best_seg_idx + 1:]
            
        return self.clean_duplicate_points_xy(raw)

    def extract_polyline_coords(self, geom):
        pts = []
        if not geom or geom.isEmpty():
            return pts
        try:
            wkb_f = QgsWkbTypes.flatType(geom.wkbType())
            if wkb_f == QgsWkbTypes.Type.LineString:
                pts = list(geom.asPolyline())
            elif wkb_f == QgsWkbTypes.Type.MultiLineString:
                mpl = geom.asMultiPolyline()
                if mpl:
                    for line in mpl:
                        pts.extend(line)
            if not pts:
                for v in geom.vertices():
                    pts.append(QgsPointXY(v.x(), v.y()))
        except Exception as _exc:
            _ignore_exc(_exc)
        return pts

    # --- Ações de Correção Individual ---
    
    def line_locate_point(self, polyline_pts, p):
        total_d = 0.0
        px, py = p[0], p[1]
        best_loc = 0.0
        min_dist_to_seg = 999999.0

        for i in range(len(polyline_pts) - 1):
            x1, y1 = polyline_pts[i]
            x2, y2 = polyline_pts[i+1]
            seg_len = math.hypot(x2 - x1, y2 - y1)
            if seg_len < 1e-9:
                continue

            t = max(0.0, min(1.0, ((px - x1)*(x2 - x1) + (py - y1)*(y2 - y1)) / (seg_len * seg_len)))
            proj_x = x1 + t * (x2 - x1)
            proj_y = y1 + t * (y2 - y1)
            d_to_seg = math.hypot(px - proj_x, py - proj_y)

            if d_to_seg < min_dist_to_seg:
                min_dist_to_seg = d_to_seg
                best_loc = total_d + t * seg_len

            total_d += seg_len

        return best_loc, total_d

    def clean_duplicate_points(self, pts):
        clean = []
        for p in pts:
            if not clean:
                clean.append(p)
            else:
                prev = clean[-1]
                if math.hypot(p[0] - prev[0], p[1] - prev[1]) > 1e-6:
                    clean.append(p)
        return clean

    def trim_polyline_by_location(self, polyline_pts, target_loc, dangle_at_end):
        current_d = 0.0
        new_pts = []

        if dangle_at_end:
            for i in range(len(polyline_pts) - 1):
                x1, y1 = polyline_pts[i]
                x2, y2 = polyline_pts[i+1]
                seg_len = math.hypot(x2 - x1, y2 - y1)

                if i == 0:
                    new_pts.append((x1, y1))

                if current_d + seg_len < target_loc - 1e-6:
                    new_pts.append((x2, y2))
                    current_d += seg_len
                else:
                    rem_len = target_loc - current_d
                    t = rem_len / seg_len if seg_len > 1e-9 else 0.0
                    tx = x1 + t * (x2 - x1)
                    ty = y1 + t * (y2 - y1)
                    new_pts.append((tx, ty))
                    break
        else:
            found_start = False
            for i in range(len(polyline_pts) - 1):
                x1, y1 = polyline_pts[i]
                x2, y2 = polyline_pts[i+1]
                seg_len = math.hypot(x2 - x1, y2 - y1)

                if not found_start:
                    if current_d + seg_len >= target_loc - 1e-6:
                        rem_len = target_loc - current_d
                        t = rem_len / seg_len if seg_len > 1e-9 else 0.0
                        tx = x1 + t * (x2 - x1)
                        ty = y1 + t * (y2 - y1)
                        new_pts.append((tx, ty))
                        new_pts.append((x2, y2))
                        found_start = True
                    current_d += seg_len
                else:
                    new_pts.append((x2, y2))
                    current_d += seg_len

        return self.clean_duplicate_points(new_pts)

    def get_xy(self, obj):
        if obj is None:
            return None, None
        if hasattr(obj, 'x') and hasattr(obj, 'y'):
            try:
                return obj.x(), obj.y()
            except Exception as _exc:
                _ignore_exc(_exc)
        if hasattr(obj, 'asPoint'):
            try:
                p = obj.asPoint()
                if p and hasattr(p, 'x'):
                    return p.x(), p.y()
            except Exception as _exc:
                _ignore_exc(_exc)
        if hasattr(obj, 'vertices'):
            try:
                for v in obj.vertices():
                    return v.x(), v.y()
            except Exception as _exc:
                _ignore_exc(_exc)
        if isinstance(obj, (tuple, list)) and len(obj) >= 2:
            return float(obj[0]), float(obj[1])
        return None, None

    def fix_dangle_snap(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            dangle_pt = err.get('geom')

            feat, layer = self.get_feature_by_fid(layer_in, fid_in, dangle_pt)
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, 'Warning', f'Line feature (FID {fid_in}) not found for Snap.')
                return False

            fid = feat.id()

            if not dangle_pt or dangle_pt.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Dangle point geometry missing.')
                return False

            px_d, py_d = self.get_xy(dangle_pt)
            if px_d is None or py_d is None:
                return False

            g_orig = feat.geometry()
            if not g_orig or g_orig.isEmpty():
                return False

            crs = layer.crs() if hasattr(layer, 'crs') else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()

            polyline_pts = self.extract_polyline_coords(g_orig)
            if not polyline_pts or len(polyline_pts) < 2:
                return False

            d_start = math.hypot(polyline_pts[0].x() - px_d, polyline_pts[0].y() - py_d)
            d_end = math.hypot(polyline_pts[-1].x() - px_d, polyline_pts[-1].y() - py_d)

            target_xy = polyline_pts[-1] if (d_end < d_start) else polyline_pts[0]
            dangle_at_end = (d_end <= d_start)

            if show_popup:
                # Single-item interactive mode: activate DangleContinuationTool on canvas
                canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
                if not canvas:
                    return False

                try:
                    self.zoom_to_geometry(dangle_pt, ref_layer=layer, scale_factor=1.5)
                except Exception as _exc:
                    _ignore_exc(_exc)

                self.continuation_tool = DangleContinuationTool(canvas, self.iface, layer, fid, QgsPointXY(target_xy.x(), target_xy.y()), dock=self, err=err)
                canvas.setMapTool(self.continuation_tool)

                msg_text = (
                    "⚡ Continuidade de Vetorização Ativada!\n\n"
                    f"• Camada '{layer.name()}' em Modo de Edição.\n"
                    f"• Ancorado exclusivamente no nó da ponta solta alvo (FID {fid}).\n"
                    "• Mova o cursor para o nó/linha de destino com Snapping ativo e clique para concluir."
                )
                QMessageBox.information(None, "Snap / Alinhar Dangle", msg_text)
                return True
            else:
                # Group mode: automatic snap to nearest vertex/segment of any nearby target feature
                layers_to_check = [layer]
                if hasattr(self, 'current_layer_b') and is_valid_qgis_obj(self.current_layer_b) and self.current_layer_b != layer:
                    layers_to_check.append(self.current_layer_b)

                candidates = []
                max_snap_dist = 0.005 if is_geo else 500.0

                for l_chk in layers_to_check:
                    if not is_valid_qgis_obj(l_chk):
                        continue
                    for f_other in l_chk.getFeatures():
                        if l_chk == layer and f_other.id() == fid:
                            continue
                        g_other = f_other.geometry()
                        if not g_other or g_other.isEmpty():
                            continue
                        g2d_other = self.make_2d_line_geom(g_other) if hasattr(self, 'make_2d_line_geom') else g_other
                        if not g2d_other or g2d_other.isEmpty():
                            g2d_other = g_other

                        coords = self.extract_polyline_coords(g2d_other)
                        if not coords or len(coords) < 2:
                            continue

                        # Check vertices of f_other
                        for pt_v in coords:
                            dist_v = math.hypot(pt_v.x() - px_d, pt_v.y() - py_d)
                            if 1e-6 < dist_v <= max_snap_dist:
                                candidates.append((dist_v, QgsPointXY(pt_v.x(), pt_v.y()), f_other.id(), l_chk))

                        # Check segments of f_other (projection)
                        for seg_i in range(len(coords) - 1):
                            x1, y1 = coords[seg_i].x(), coords[seg_i].y()
                            x2, y2 = coords[seg_i + 1].x(), coords[seg_i + 1].y()
                            dx, dy = x2 - x1, y2 - y1
                            seg_len_sq = dx * dx + dy * dy
                            if seg_len_sq < 1e-12:
                                continue
                            t = max(0.0, min(1.0, ((px_d - x1) * dx + (py_d - y1) * dy) / seg_len_sq))
                            proj_x = x1 + t * dx
                            proj_y = y1 + t * dy
                            dist_seg = math.hypot(px_d - proj_x, py_d - proj_y)
                            if 1e-6 < dist_seg <= max_snap_dist:
                                candidates.append((dist_seg, QgsPointXY(proj_x, proj_y), f_other.id(), l_chk))

                if not candidates:
                    return False

                candidates.sort(key=lambda x: x[0])
                best_dist, hit_pt_xy, target_fid, target_layer = candidates[0]

                parts = []
                try:
                    if g_orig.isMultipart():
                        for sub in g_orig.asMultiPolyline():
                            if sub and len(sub) >= 2:
                                parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
                    else:
                        sub = g_orig.asPolyline()
                        if sub and len(sub) >= 2:
                            parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
                except Exception as _exc:
                    _ignore_exc(_exc)

                if not parts:
                    parts = [[QgsPointXY(p.x(), p.y()) for p in polyline_pts]]

                if dangle_at_end:
                    parts[0][-1] = hit_pt_xy
                else:
                    parts[0][0] = hit_pt_xy

                is_multi = False
                try:
                    if g_orig.isMultipart() or (hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType())):
                        is_multi = True
                except Exception as _exc:
                    _ignore_exc(_exc)

                if is_multi:
                    g_snapped = QgsGeometry.fromMultiPolylineXY(parts)
                else:
                    g_snapped = QgsGeometry.fromPolylineXY(parts[0])

                if not g_snapped or g_snapped.isEmpty():
                    return False

                if not layer.isEditable():
                    layer.startEditing()
                layer.changeGeometry(fid, g_snapped)

                # Insert shared vertex in target feature
                try:
                    if is_valid_qgis_obj(target_layer) and target_fid is not None:
                        target_feat = target_layer.getFeature(target_fid)
                        if target_feat and target_feat.isValid():
                            g_target = target_feat.geometry()
                            if g_target and not g_target.isEmpty():
                                p_hit_geom = QgsGeometry.fromPointXY(hit_pt_xy)
                                if not self.line_has_vertex_at_point(g_target, hit_pt_xy, eps=1e-5 if is_geo else 0.001):
                                    snapped_g = self.insert_point_into_line_geom(g_target, p_hit_geom, target_layer)
                                    if snapped_g and not snapped_g.isEmpty() and not snapped_g.equals(g_target):
                                        if target_layer != layer and not target_layer.isEditable():
                                            target_layer.startEditing()
                                        target_layer.changeGeometry(target_fid, snapped_g)
                                        if target_layer != layer:
                                            target_layer.commitChanges()
                except Exception as ex_node:
                    print(f"Notice: Target node insertion skipped for Group Snap: {ex_node}")

                c = layer.commitChanges()
                if c:
                    self.mark_as_fixed(err, "🧲 Snap / Alinhar", show_popup=False, refresh_ui=refresh_ui)
                    return True
                return False
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, "Error", f"Failed to enable Snap tool: {e}")
            return False
    def fix_dangle_trim(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            dangle_pt = err.get('geom')

            feat, layer = self.get_feature_by_fid(layer_in, fid_in, dangle_pt)
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, "Warning", f"Line feature (FID {fid_in}) não encontrada para efetuar Trim.")
                return False

            fid = feat.id()

            if not dangle_pt or dangle_pt.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Dangle point geometry missing.")
                return False

            g_orig = feat.geometry()
            if not g_orig or g_orig.isEmpty():
                return False

            px_d, py_d = self.get_xy(dangle_pt)
            if px_d is None or py_d is None:
                return False

            crs = layer.crs() if hasattr(layer, 'crs') else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()

            # Extract polyline parts cleanly from geometry (handles LineString and MultiLineString)
            parts = []
            try:
                if g_orig.isMultipart():
                    for sub in g_orig.asMultiPolyline():
                        if sub and len(sub) >= 2:
                            parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
                else:
                    sub = g_orig.asPolyline()
                    if sub and len(sub) >= 2:
                        parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
            except Exception as _exc:
                _ignore_exc(_exc)

            if not parts:
                coords = self.extract_polyline_coords(g_orig)
                if coords and len(coords) >= 2:
                    parts = [[QgsPointXY(p.x(), p.y()) for p in coords]]

            if not parts:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Geometria de linha inválida para efetuar Trim.")
                return False

            # Find which subline part contains the dangle point at its start or end
            best_part_idx = -1
            best_dangle_dist = 999999.0
            best_dangle_at_end = False

            for p_i, poly in enumerate(parts):
                d_start = math.hypot(poly[0].x() - px_d, poly[0].y() - py_d)
                d_end = math.hypot(poly[-1].x() - px_d, poly[-1].y() - py_d)
                m_dist = min(d_start, d_end)
                if m_dist < best_dangle_dist:
                    best_dangle_dist = m_dist
                    best_part_idx = p_i
                    best_dangle_at_end = (d_end <= d_start)

            if best_part_idx < 0:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Could not locate dangle point on line.")
                return False

            poly_target = parts[best_part_idx]
            dangle_at_end = best_dangle_at_end

            # Search ALL physical intersections with other lines
            g2d_orig = self.make_2d_line_geom(g_orig)
            layers_to_check = [layer]
            if hasattr(self, 'current_layer_b') and is_valid_qgis_obj(self.current_layer_b) and self.current_layer_b != layer:
                layers_to_check.append(self.current_layer_b)

            eps_tol = 1e-5 if is_geo else 0.001
            candidates = []

            for l_chk in layers_to_check:
                if not is_valid_qgis_obj(l_chk):
                    continue
                for f_other in l_chk.getFeatures():
                    if l_chk == layer and f_other.id() == fid:
                        continue
                    g_other = f_other.geometry()
                    if not g_other or g_other.isEmpty():
                        continue
                    g2d_other = self.make_2d_line_geom(g_other)
                    if not g2d_other or g2d_other.isEmpty():
                        g2d_other = g_other

                    if g2d_orig.intersects(g2d_other):
                        inter = g2d_orig.intersection(g2d_other)
                        if inter and not inter.isEmpty():
                            pts_inter = self.extract_all_intersection_points(inter)
                            if not pts_inter:
                                pts_inter = self.extract_crossing_points(inter)

                            for p_cand in pts_inter:
                                cx, cy = self.get_xy(p_cand)
                                if cx is None or cy is None:
                                    continue

                                # Locate projection of (cx, cy) onto poly_target segments
                                for s_i in range(len(poly_target) - 1):
                                    x1, y1 = poly_target[s_i].x(), poly_target[s_i].y()
                                    x2, y2 = poly_target[s_i + 1].x(), poly_target[s_i + 1].y()
                                    dx, dy = x2 - x1, y2 - y1
                                    seg_len_sq = dx * dx + dy * dy
                                    if seg_len_sq < 1e-12:
                                        continue
                                    t = max(0.0, min(1.0, ((cx - x1) * dx + (cy - y1) * dy) / seg_len_sq))
                                    proj_x = x1 + t * dx
                                    proj_y = y1 + t * dy
                                    dist_to_seg = math.hypot(cx - proj_x, cy - proj_y)

                                    seg_tol = 5e-5 if is_geo else 0.05
                                    min_trim_len = 1e-6 if is_geo else 1e-4
                                    if dist_to_seg <= seg_tol:
                                        # Calculate distance from proj_pt to dangle end along poly_target
                                        if dangle_at_end:
                                            dist_to_dangle = math.hypot(proj_x - x2, proj_y - y2)
                                            for k in range(s_i + 1, len(poly_target) - 1):
                                                dist_to_dangle += math.hypot(poly_target[k+1].x() - poly_target[k].x(), poly_target[k+1].y() - poly_target[k].y())
                                        else:
                                            dist_to_dangle = math.hypot(proj_x - x1, proj_y - y1)
                                            for k in range(0, s_i):
                                                dist_to_dangle += math.hypot(poly_target[k+1].x() - poly_target[k].x(), poly_target[k+1].y() - poly_target[k].y())

                                        if dist_to_dangle > min_trim_len:
                                            candidates.append((dist_to_dangle, best_part_idx, s_i, QgsPointXY(proj_x, proj_y), f_other.id(), l_chk))

            if not candidates:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Nenhum ponto de interseção encontrado ao longo da linha para efetuar o corte (Trim).")
                return False

            # Sort candidates by distance to dangle (smallest first = closest intersection to dangle tip)
            candidates.sort(key=lambda x: x[0])
            best_dist, target_part_idx, seg_i, P_proj, target_fid, target_layer = candidates[0]

            # Perform surgical trim on parts[target_part_idx]
            poly = parts[target_part_idx]
            if dangle_at_end:
                trimmed_poly = poly[:seg_i + 1] + [P_proj]
            else:
                trimmed_poly = [P_proj] + poly[seg_i + 1:]

            # Clean duplicate adjacent vertices
            clean_poly = []
            for p in trimmed_poly:
                if not clean_poly or math.hypot(p.x() - clean_poly[-1].x(), p.y() - clean_poly[-1].y()) > 1e-6:
                    clean_poly.append(p)

            if len(clean_poly) < 2:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "A operação de Trim resultaria numa linha nula.")
                return False

            parts[target_part_idx] = clean_poly

            # Rebuild geometry preserving original multipart or single part structure
            is_multi = False
            try:
                if g_orig.isMultipart() or (hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType())):
                    is_multi = True
            except Exception as _exc:
                _ignore_exc(_exc)

            if is_multi:
                g_trimmed = QgsGeometry.fromMultiPolylineXY(parts)
            else:
                g_trimmed = QgsGeometry.fromPolylineXY(parts[0])

            if not g_trimmed or g_trimmed.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Failed to generate trimmed geometry.")
                return False

            if not layer.isEditable():
                layer.startEditing()
            layer.changeGeometry(fid, g_trimmed)

            # Trim only recedes the dangle line; target feature and attributes remain 100% untouched
            pass

            c = layer.commitChanges()
            if c:
                self.mark_as_fixed(err, "📐 Trim", show_popup=False, refresh_ui=refresh_ui)
                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                if show_popup:
                    msg_info = "Dangle overhang successfully trimmed at intersection with feature FID " + str(target_fid) + "!"
                    QMessageBox.information(None, "Success", msg_info)
                return True
            else:
                if show_popup:
                    QMessageBox.critical(None, "Error", "Could not save Trim changes to QGIS.")
                return False
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Failed to execute Trim: {e}")

    
    def fix_dangle_extend(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            dangle_pt = err.get('geom')

            feat, layer = self.get_feature_by_fid(layer_in, fid_in, dangle_pt)
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, 'Warning', f'Line feature (FID {fid_in}) not found for Extend.')
                return False

            fid = feat.id()

            if not dangle_pt or dangle_pt.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Dangle point geometry missing.')
                return False

            px_d, py_d = self.get_xy(dangle_pt)
            if px_d is None or py_d is None:
                return False

            g_orig = feat.geometry()
            if not g_orig or g_orig.isEmpty():
                return False

            crs = layer.crs() if hasattr(layer, 'crs') else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()

            parts = []
            try:
                if g_orig.isMultipart():
                    for sub in g_orig.asMultiPolyline():
                        if sub and len(sub) >= 2:
                            parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
                else:
                    sub = g_orig.asPolyline()
                    if sub and len(sub) >= 2:
                        parts.append([QgsPointXY(p.x(), p.y()) for p in sub])
            except Exception as _exc:
                _ignore_exc(_exc)

            if not parts:
                coords = self.extract_polyline_coords(g_orig)
                if coords and len(coords) >= 2:
                    parts = [[QgsPointXY(p.x(), p.y()) for p in coords]]

            if not parts:
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Invalid line geometry for Extend.')
                return False

            best_part_idx = -1
            best_dangle_dist = 999999.0
            best_dangle_at_end = False

            for p_i, poly in enumerate(parts):
                d_start = math.hypot(poly[0].x() - px_d, poly[0].y() - py_d)
                d_end = math.hypot(poly[-1].x() - px_d, poly[-1].y() - py_d)
                m_dist = min(d_start, d_end)
                if m_dist < best_dangle_dist:
                    best_dangle_dist = m_dist
                    best_part_idx = p_i
                    best_dangle_at_end = (d_end <= d_start)

            if best_part_idx < 0:
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Could not locate dangle point on line.')
                return False

            poly_target = parts[best_part_idx]
            dangle_at_end = best_dangle_at_end

            v_dangle = poly_target[-1] if dangle_at_end else poly_target[0]
            v_prev = None
            if dangle_at_end:
                for idx_p in range(len(poly_target) - 2, -1, -1):
                    if math.hypot(poly_target[idx_p].x() - v_dangle.x(), poly_target[idx_p].y() - v_dangle.y()) > 1e-6:
                        v_prev = poly_target[idx_p]
                        break
            else:
                for idx_p in range(1, len(poly_target)):
                    if math.hypot(poly_target[idx_p].x() - v_dangle.x(), poly_target[idx_p].y() - v_dangle.y()) > 1e-6:
                        v_prev = poly_target[idx_p]
                        break

            if not v_prev:
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Could not determine direction vector for Extend.')
                return False

            dx = v_dangle.x() - v_prev.x()
            dy = v_dangle.y() - v_prev.y()
            len_vec = math.hypot(dx, dy)

            if len_vec < 1e-9:
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Zero-length direction vector for Extend.')
                return False

            ux = dx / len_vec
            uy = dy / len_vec

            ext = layer.extent() if hasattr(layer, 'extent') else None
            if ext and not ext.isEmpty():
                ext_diag = math.hypot(ext.width(), ext.height())
                ray_length = max(5.0 if is_geo else 100000.0, ext_diag * 20.0)
            else:
                ray_length = 5.0 if is_geo else 100000.0

            ray_end = QgsPointXY(v_dangle.x() + ux * ray_length, v_dangle.y() + uy * ray_length)
            ray_geom = QgsGeometry.fromPolylineXY([v_dangle, ray_end])

            layers_to_check = [layer]
            if hasattr(self, 'current_layer_b') and is_valid_qgis_obj(self.current_layer_b) and self.current_layer_b != layer:
                layers_to_check.append(self.current_layer_b)

            snap_tol = 0.00005 if is_geo else 2.0
            min_extend_dist = 0.000005 if is_geo else 0.05  # Minimum 5 cm in meters or 0.000005 deg
            ray_hits = []

            for l_chk in layers_to_check:
                if not is_valid_qgis_obj(l_chk):
                    continue
                for f_other in l_chk.getFeatures():
                    if l_chk == layer and f_other.id() == fid:
                        continue
                    g_other = f_other.geometry()
                    if not g_other or g_other.isEmpty():
                        continue
                    g2d_other = self.make_2d_line_geom(g_other) if hasattr(self, 'make_2d_line_geom') else g_other
                    if not g2d_other or g2d_other.isEmpty():
                        g2d_other = g_other

                    coords = self.extract_polyline_coords(g2d_other)
                    if coords and len(coords) >= 2:
                        for seg_i in range(len(coords) - 1):
                            x1, y1 = coords[seg_i].x(), coords[seg_i].y()
                            x2, y2 = coords[seg_i+1].x(), coords[seg_i+1].y()

                            vx = x2 - x1
                            vy = y2 - y1
                            det = ux * vy - uy * vx
                            if abs(det) > 1e-12:
                                dx_p = x1 - v_dangle.x()
                                dy_p = y1 - v_dangle.y()
                                t_val = (dx_p * vy - dy_p * vx) / det
                                s_val = (dx_p * uy - dy_p * ux) / det
                                if t_val > min_extend_dist and -1e-4 <= s_val <= 1.0001:
                                    s_clamped = max(0.0, min(1.0, s_val))
                                    hx = x1 + s_clamped * vx
                                    hy = y1 + s_clamped * vy
                                    ray_hits.append((t_val, QgsPointXY(hx, hy), f_other.id(), l_chk))
                                    continue

                            dx1 = x1 - v_dangle.x()
                            dy1 = y1 - v_dangle.y()
                            t1 = dx1 * ux + dy1 * uy
                            if t1 > min_extend_dist:
                                perp1 = math.hypot(dx1 - t1 * ux, dy1 - t1 * uy)
                                if perp1 <= snap_tol:
                                    ray_hits.append((t1, QgsPointXY(v_dangle.x() + t1 * ux, v_dangle.y() + t1 * uy), f_other.id(), l_chk))

                    try:
                        if ray_geom.intersects(g2d_other):
                            inter = ray_geom.intersection(g2d_other)
                            if inter and not inter.isEmpty():
                                pts_inter = self.extract_all_intersection_points(inter) if hasattr(self, 'extract_all_intersection_points') else []
                                if not pts_inter and hasattr(self, 'extract_crossing_points'):
                                    pts_inter = self.extract_crossing_points(inter)

                                for p_hit in pts_inter:
                                    hx, hy = self.get_xy(p_hit)
                                    if hx is not None and hy is not None:
                                        proj_t = (hx - v_dangle.x()) * ux + (hy - v_dangle.y()) * uy
                                        if proj_t > min_extend_dist:
                                            ray_hits.append((proj_t, QgsPointXY(hx, hy), f_other.id(), l_chk))
                    except Exception as _exc:
                        _ignore_exc(_exc)

            valid_ray_hits = [h for h in ray_hits if h[0] > min_extend_dist]

            if not valid_ray_hits:
                if show_popup:
                    QMessageBox.warning(None, 'Extend Cancelado', 'Não existe nenhuma linha à frente na trajetória vetorial para efetuar o Extend. O Extend não foi executado.')
                return False

            valid_ray_hits.sort(key=lambda x: x[0])
            hit_dist, hit_pt_xy, target_fid, target_layer = valid_ray_hits[0]

            # PRESERVE ALL EXISTING CURVE VERTICES verbatim! Only append/prepend hit_pt_xy!
            if dangle_at_end:
                new_poly = poly_target + [hit_pt_xy]
            else:
                new_poly = [hit_pt_xy] + poly_target

            clean_poly = []
            for p in new_poly:
                if not clean_poly or math.hypot(p.x() - clean_poly[-1].x(), p.y() - clean_poly[-1].y()) > 1e-6:
                    clean_poly.append(p)

            parts[best_part_idx] = clean_poly

            is_multi = False
            try:
                if g_orig.isMultipart() or (hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType())):
                    is_multi = True
            except Exception as _exc:
                _ignore_exc(_exc)

            if is_multi:
                g_extended = QgsGeometry.fromMultiPolylineXY(parts)
            else:
                g_extended = QgsGeometry.fromPolylineXY(parts[0])

            if not g_extended or g_extended.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, 'Warning', 'Failed to generate extended geometry.')
                return False

            if not layer.isEditable():
                layer.startEditing()
            layer.changeGeometry(fid, g_extended)

                        # Insert shared vertex in target feature to guarantee topological connection ("fechar na vertice da feicao")
            try:
                if is_valid_qgis_obj(target_layer) and target_fid is not None:
                    target_feat = target_layer.getFeature(target_fid)
                    if target_feat and target_feat.isValid():
                        g_target = target_feat.geometry()
                        if g_target and not g_target.isEmpty():
                            p_hit_geom = QgsGeometry.fromPointXY(hit_pt_xy)
                            if not self.line_has_vertex_at_point(g_target, hit_pt_xy, eps=1e-5 if is_geo else 0.001):
                                snapped_g = self.insert_point_into_line_geom(g_target, p_hit_geom, target_layer)
                                if snapped_g and not snapped_g.isEmpty() and not snapped_g.equals(g_target):
                                    if target_layer != layer and not target_layer.isEditable():
                                        target_layer.startEditing()
                                    target_layer.changeGeometry(target_fid, snapped_g)
                                    if target_layer != layer:
                                        target_layer.commitChanges()
            except Exception as ex_node:
                print(f"Notice: Target node insertion skipped for Extend: {ex_node}")

            c = layer.commitChanges()
            if c:
                layer.triggerRepaint()
                self.mark_as_fixed(err, '📐 Extend', show_popup=False, refresh_ui=refresh_ui)
                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                if show_popup:
                    QMessageBox.information(None, 'Success', f'📐 Dangle extended successfully to target line (FID {target_fid}) with shared node topology!')
                return True
            else:
                if show_popup:
                    QMessageBox.critical(None, 'Error', 'Could not save layer edits for Extend.')
                return False
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, 'Error', f'Failed to execute Extend: {e}')
            return False

    def fix_line_intersection_insert_node(self, err, show_popup=True, refresh_ui=True, start_edit=True, commit_edit=True):
        try:
            self.save_error_backup(err)
            layer_a_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            layer_b_in = err.get('layer_b', layer_a_in)

            fid1_in = err.get('f1_id')
            fid2_in = err.get('f2_id')
            inter_geom = err.get('geom')

            f1, layer_a = self.get_feature_by_fid(layer_a_in, fid1_in, inter_geom)
            f2, layer_b = self.get_feature_by_fid(layer_b_in, fid2_in, inter_geom)

            if not f1 or not f1.isValid() or not inter_geom or inter_geom.isEmpty():
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Não foi possível carregar as feições ou a geometria da interseção está vazia.")
                return False

            fid1 = f1.id()
            fid2 = f2.id() if (f2 and f2.isValid()) else None

            px, py = self.get_xy(inter_geom)
            if px is None or py is None:
                pts = self.extract_all_intersection_points(inter_geom)
                if not pts:
                    pts = self.extract_crossing_points(inter_geom)
                if pts:
                    px, py = self.get_xy(pts[0])

            if px is None or py is None:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Não foi possível determinar as coordenadas (X, Y) do ponto de interseção.")
                return False

            p_geom = QgsGeometry.fromPointXY(QgsPointXY(px, py))

            if start_edit:
                if is_valid_qgis_obj(layer_a) and not layer_a.isEditable():
                    layer_a.startEditing()
                if is_valid_qgis_obj(layer_b) and layer_b != layer_a and not layer_b.isEditable():
                    layer_b.startEditing()

            g1_orig = f1.geometry()
            snapped_g1 = self.insert_point_into_line_geom(g1_orig, p_geom, layer_a)
            mod1 = False
            if snapped_g1 and not snapped_g1.isEmpty() and not snapped_g1.equals(g1_orig):
                layer_a.changeGeometry(fid1, snapped_g1)
                mod1 = True

            mod2 = False
            if f2 and f2.isValid() and is_valid_qgis_obj(layer_b):
                g2_orig = f2.geometry()
                snapped_g2 = self.insert_point_into_line_geom(g2_orig, p_geom, layer_b)
                if snapped_g2 and not snapped_g2.isEmpty() and not snapped_g2.equals(g2_orig):
                    layer_b.changeGeometry(fid2, snapped_g2)
                    mod2 = True

            if commit_edit:
                c_a = layer_a.commitChanges() if (mod1 or layer_a.isEditable()) else True
                c_b = layer_b.commitChanges() if (layer_b and layer_b != layer_a and (mod2 or layer_b.isEditable())) else True
                if c_a and is_valid_qgis_obj(layer_a):
                    layer_a.triggerRepaint()
                if c_b and is_valid_qgis_obj(layer_b) and layer_b != layer_a:
                    layer_b.triggerRepaint()

            if mod1 or mod2:
                if show_popup:
                    fids_msg = f"FID {fid1}" + (f" and FID {fid2}" if fid2 is not None else "")
                    QMessageBox.information(None, "Success", f"📍 Nó de interseção inserido com sucesso nas linhas {fids_msg}!")
                self.mark_as_fixed(err, "📍 Insert Node", show_popup=False, refresh_ui=refresh_ui)
            else:
                if show_popup:
                    QMessageBox.information(None, "Information", f"O nó de interseção ({px:.4f}, {py:.4f}) já se encontrava presente nas feições.")
                self.mark_as_fixed(err, "📍 Node Already Exists", show_popup=False, refresh_ui=refresh_ui)
            return True
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, "Error", f"Falha ao inserir nó na interseção: {e}")
            return False


    def fix_line_intersection_split(self, err):
        try:
            self.save_error_backup(err)
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', layer_a)
            if not layer_b:
                layer_b = layer_a

            fid1 = err.get('f1_id')
            fid2 = err.get('f2_id')
            inter_geom = err.get('geom')

            f1 = layer_a.getFeature(fid1) if fid1 is not None else None
            f2 = layer_b.getFeature(fid2) if (fid2 is not None and hasattr(layer_b, 'getFeature')) else None

            if not f1 or not f1.isValid() or not inter_geom or inter_geom.isEmpty():
                return

            px, py = self.get_xy(inter_geom)
            if px is None or py is None:
                pts = self.extract_all_intersection_points(inter_geom)
                if not pts:
                    pts = self.extract_crossing_points(inter_geom)
                if pts:
                    px, py = self.get_xy(pts[0])

            if px is None or py is None:
                QMessageBox.warning(None, "Warning", "Could not determine intersection coordinates to split.")
                return

            p_geom = QgsGeometry.fromPointXY(QgsPointXY(px, py))

            layer_a.startEditing()
            if layer_b != layer_a and not layer_b.isEditable():
                layer_b.startEditing()

            split_count = 0

            def perform_split_on_feature(feat_obj, layer_obj):
                nonlocal split_count
                parts_geoms = self.split_feature_line_by_point(feat_obj, p_geom, layer_obj)
                if len(parts_geoms) == 2:
                    layer_obj.changeGeometry(feat_obj.id(), parts_geoms[0])
                    new_f = QgsFeature(feat_obj)
                    new_f.setGeometry(parts_geoms[1])
                    layer_obj.addFeature(new_f)
                    split_count += 1
                    return True
                else:
                    g_node = self.insert_point_into_line_geom(feat_obj.geometry(), p_geom)
                    if g_node and not g_node.isEmpty():
                        layer_obj.changeGeometry(feat_obj.id(), g_node)
                    return False

            perform_split_on_feature(f1, layer_a)
            if f2 and f2.isValid():
                perform_split_on_feature(f2, layer_b)

            c_a = layer_a.commitChanges()
            c_b = layer_b.commitChanges() if (layer_b and layer_b != layer_a) else True

            if c_a and c_b:
                fids_msg = f"FID {fid1}" + (f" and FID {fid2}" if fid2 is not None else "")
                QMessageBox.information(
                    None, "Success",
                    f"⚡ Linhas seccionadas com sucesso!\n\nAs linhas ({fids_msg}) foram divididas no ponto de interseção (X: {px:.3f}, Y: {py:.3f}), criando segmentos de linha separados e conectados pelo novo nó de cruzamento com 100% dos atributos alfanuméricos preservados."
                )
                self.mark_as_fixed(err, "✂️ Seccionar Linha")
            else:
                QMessageBox.critical(None, "Error", "Could not save changes to the layer.")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao seccionar linhas na interseção: {e}")

    def extract_all_polyline_parts(self, geom):
        parts = []
        if not geom or geom.isEmpty():
            return parts
        try:
            g2d = self.make_2d_line_geom(geom) if hasattr(self, 'make_2d_line_geom') else geom
            if not g2d or g2d.isEmpty():
                g2d = geom
            
            wkb_flat = QgsWkbTypes.flatType(g2d.wkbType())
            if wkb_flat == QgsWkbTypes.Type.LineString:
                verts = [QgsPointXY(v.x(), v.y()) for v in g2d.vertices()]
                if len(verts) >= 2:
                    parts.append(verts)
            elif wkb_flat == QgsWkbTypes.Type.MultiLineString:
                for part in g2d.constParts():
                    p_geom = QgsGeometry(part.clone())
                    verts = [QgsPointXY(v.x(), v.y()) for v in p_geom.vertices()]
                    if len(verts) >= 2:
                        parts.append(verts)
            else:
                verts = [QgsPointXY(v.x(), v.y()) for v in g2d.vertices()]
                if len(verts) >= 2:
                    parts.append(verts)
        except Exception as e:
            print(f"extract_all_polyline_parts error: {e}")
        return parts

    def merge_polyline_parts(self, parts, eps=1e-4):
        if not parts:
            return []
        
        lines = [[QgsPointXY(pt.x(), pt.y()) for pt in p] for p in parts if p and len(p) >= 2]
        if not lines:
            return []

        merged_any = True
        while merged_any and len(lines) > 1:
            merged_any = False
            i = 0
            while i < len(lines):
                j = i + 1
                while j < len(lines):
                    l1 = lines[i]
                    l2 = lines[j]

                    p1_start, p1_end = l1[0], l1[-1]
                    p2_start, p2_end = l2[0], l2[-1]

                    def d(a, b):
                        return math.hypot(a.x()-b.x(), a.y()-b.y())

                    joined = None
                    if d(p1_end, p2_start) <= eps:
                        joined = l1 + l2[1:]
                    elif d(p1_end, p2_end) <= eps:
                        joined = l1 + list(reversed(l2[:-1]))
                    elif d(p1_start, p2_start) <= eps:
                        joined = list(reversed(l1)) + l2[1:]
                    elif d(p1_start, p2_end) <= eps:
                        joined = l2 + l1[1:]

                    if joined is not None:
                        clean_j = []
                        for pt in joined:
                            if not clean_j or d(pt, clean_j[-1]) > 1e-7:
                                clean_j.append(pt)
                        lines[i] = clean_j
                        lines.pop(j)
                        merged_any = True
                        break
                    else:
                        j += 1
                if merged_any:
                    break
                i += 1

        return lines

    def rebuild_line_geometry(self, layer, parts):
        if not parts:
            return QgsGeometry()
        
        is_multi = False
        try:
            if hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType()):
                is_multi = True
        except Exception as _exc:
            _ignore_exc(_exc)

        if is_multi or len(parts) > 1:
            return QgsGeometry.fromMultiPolylineXY(parts)
        else:
            return QgsGeometry.fromPolylineXY(parts[0])

    def merge_feature_attributes_on_dissolve(self, layer, fid_keep, feat_keep, feat_del):
        try:
            if not is_valid_qgis_obj(layer) or not feat_keep or not feat_del:
                return
            attrs_keep = feat_keep.attributes()
            attrs_del = feat_del.attributes()
            fields = layer.fields() if hasattr(layer, 'fields') else None

            def _is_empty_attr(v):
                if v is None:
                    return True
                try:
                    if hasattr(v, 'isNull') and v.isNull():
                        return True
                except Exception as _exc:
                    _ignore_exc(_exc)
                s = str(v).strip()
                return s == '' or s == 'NULL' or s == 'None'

            count_keep = sum(1 for v in attrs_keep if not _is_empty_attr(v))
            count_del = sum(1 for v in attrs_del if not _is_empty_attr(v))

            for idx, val_del in enumerate(attrs_del):
                if _is_empty_attr(val_del):
                    continue
                cur_val = attrs_keep[idx] if idx < len(attrs_keep) else None
                if _is_empty_attr(cur_val) or (count_del > count_keep and not (fields and idx < len(fields) and fields[idx].name().lower() in ('fid', 'ogc_fid', 'id'))):
                    layer.changeAttributeValue(int(fid_keep), idx, val_del)
        except Exception as e:
            print(f"Notice: Attribute merge on dissolve skipped: {e}")

    def fix_pseudo_node_merge(self, err):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid1_in = err.get('f1_id')
            fid2_in = err.get('f2_id')
            err_geom = err.get('geom')

            if fid1_in is None:
                QMessageBox.warning(None, "Warning", "Could not identify the pseudo-node feature.")
                return

            f1, layer = self.get_feature_by_fid(layer_in, fid1_in, err_geom)
            if not f1 or not f1.isValid() or not is_valid_qgis_obj(layer):
                QMessageBox.warning(None, "Warning", f"Feature FID {fid1_in} não encontrada na camada.")
                return

            fid1 = f1.id()

            if fid2_in is None or fid1_in == fid2_in:
                g1 = f1.geometry()
                if not g1 or g1.isEmpty():
                    QMessageBox.warning(None, "Warning", "Geometria da feição vazia.")
                    return
                parts1 = self.extract_all_polyline_parts(g1)
                merged_parts = self.merge_polyline_parts(parts1)
                g_clean = self.rebuild_line_geometry(layer, merged_parts)
                if not layer.isEditable():
                    layer.startEditing()
                layer.changeGeometry(fid1, g_clean)
                c = layer.commitChanges()
                if c:
                    layer.triggerRepaint()
                    self.mark_as_fixed(err, "🔗 Dissolve Pseudo-Node")
                    QMessageBox.information(None, "Success", f"⚡ Pseudo-nó interno na Feature FID {fid1} dissolvido com sucesso!")
                else:
                    QMessageBox.critical(None, "Error", f"Falha ao guardar edições na camada para a feição FID {fid1}.")
                return

            f2 = layer.getFeature(int(fid2_in)) if hasattr(layer, 'getFeature') else None
            if not f2 or not f2.isValid():
                f2, _ = self.get_feature_by_fid(layer, fid2_in, err_geom)
            if not f2 or not f2.isValid():
                QMessageBox.warning(None, "Warning", f"Feição secundária FID {fid2_in} não encontrada na camada.")
                return

            fid2 = f2.id()
            if fid2 == fid1:
                g1 = f1.geometry()
                parts1 = self.extract_all_polyline_parts(g1)
                merged_parts = self.merge_polyline_parts(parts1)
                g_clean = self.rebuild_line_geometry(layer, merged_parts)
                if not layer.isEditable():
                    layer.startEditing()
                layer.changeGeometry(fid1, g_clean)
                c = layer.commitChanges()
                if c:
                    layer.triggerRepaint()
                    self.mark_as_fixed(err, "🔗 Dissolve Pseudo-Node")
                    QMessageBox.information(None, "Success", f"⚡ Pseudo-nó na Feature FID {fid1} dissolvido com sucesso!")
                return

            g1 = f1.geometry()
            g2 = f2.geometry()

            parts1 = self.extract_all_polyline_parts(g1)
            parts2 = self.extract_all_polyline_parts(g2)

            if not parts1 or not parts2:
                QMessageBox.warning(None, "Warning", "Invalid line geometries for dissolving pseudo-node.")
                return

            merged_parts = self.merge_polyline_parts(parts1 + parts2)
            g_clean = self.rebuild_line_geometry(layer, merged_parts)

            if not layer.isEditable():
                layer.startEditing()
            self.merge_feature_attributes_on_dissolve(layer, fid1, f1, f2)
            layer.changeGeometry(fid1, g_clean)
            self.safe_delete_feature(layer, fid2)
            c = layer.commitChanges()

            if c:
                layer.triggerRepaint()
                self.mark_as_fixed(err, "🔗 Dissolve Pseudo-Node")
                msg_pn = f"⚡ Pseudo-node successfully dissolved! Unified lines FID {fid1} and FID {fid2}."
                QMessageBox.information(None, "Success", msg_pn)
            else:
                QMessageBox.critical(None, "Error", "Could not save merge changes in QGIS.")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Failed to dissolve pseudo-node: {e}")
    def fix_invalid_geometry(self, err):
        try:
            self.save_error_backup(err)
            layer = err.get('layer_a', self.current_layer_a)
            fid = err.get('f1_id')
            feat = layer.getFeature(fid)
            if feat and feat.isValid():
                layer.startEditing()
                valid_g = feat.geometry().makeValid()
                valid_g = self.clean_and_purify_polygon(valid_g, layer)
                if valid_g and not valid_g.isEmpty():
                    layer.changeGeometry(fid, valid_g)
                    layer.commitChanges()
                    QMessageBox.information(None, "Success", f"Geometria da Feature FID {fid} corrigida com makeValid()!")
                    self.mark_as_fixed(err, "🛠️ MakeValid (OGC)")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao corrigir geometria: {e}")

    def compare_and_fix_duplicate(self, err):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid1_in = err.get('f1_id')
            fid2_in = err.get('f2_id')
            err_geom = err.get('geom')

            feat1, layer = self.get_feature_by_fid(layer_in, fid1_in, None)
            feat2, _ = self.get_feature_by_fid(layer if is_valid_qgis_obj(layer) else layer_in, fid2_in, None)

            if not is_valid_qgis_obj(layer) or not feat1 or not feat1.isValid() or not feat2 or not feat2.isValid():
                QMessageBox.warning(None, "Warning", "Could not load both features.")
                return

            fid1 = feat1.id()
            fid2 = feat2.id()
            if fid1 == fid2:
                QMessageBox.warning(None, "Warning", "Both references point to the same feature.")
                return

            dlg = AttributeCompareDialog(self, layer, feat1, feat2, err)
            res = dlg.exec()
            if res == QDialog.DialogCode.Accepted or res == 1:
                action = dlg.selected_action
                if action == "keep_1":
                    self.fix_duplicate_feature(
                        err, fid_to_delete=fid2, fid_to_keep=fid1, merge_attrs=False,
                        custom_keep_attrs=dlg.edited_attrs1, modified_idxs=dlg.modified_idxs1
                    )
                elif action == "keep_2":
                    self.fix_duplicate_feature(
                        err, fid_to_delete=fid1, fid_to_keep=fid2, merge_attrs=False,
                        custom_keep_attrs=dlg.edited_attrs2, modified_idxs=dlg.modified_idxs2
                    )
                elif action == "merge_1":
                    self.fix_duplicate_feature(
                        err, fid_to_delete=fid2, fid_to_keep=fid1, merge_attrs=True,
                        custom_keep_attrs=dlg.edited_attrs1, modified_idxs=dlg.modified_idxs1,
                        custom_del_attrs=dlg.edited_attrs2
                    )
                elif action == "merge_2":
                    self.fix_duplicate_feature(
                        err, fid_to_delete=fid1, fid_to_keep=fid2, merge_attrs=True,
                        custom_keep_attrs=dlg.edited_attrs2, modified_idxs=dlg.modified_idxs2,
                        custom_del_attrs=dlg.edited_attrs1
                    )
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao comparar atributos: {e}")

    def fix_duplicate_feature(self, err, fid_to_delete=None, fid_to_keep=None, merge_attrs=False, custom_keep_attrs=None, modified_idxs=None, custom_del_attrs=None):
        try:
            self.save_error_backup(err)
            layer = err.get('layer_a', getattr(self, 'current_layer_a', None))
            if not is_valid_qgis_obj(layer):
                layer = getattr(self, 'current_layer_a', None)
            if not is_valid_qgis_obj(layer):
                QMessageBox.warning(None, "Warning", "Invalid layer for removing duplicate.")
                return

            if fid_to_delete is None:
                fid_to_delete = err.get('f2_id')
                fid_to_keep = err.get('f1_id')

            if fid_to_delete is None:
                return

            # Look up STRICTLY by exact FID (never spatial fallback!) so we never delete the surviving feature
            feat_del, _ = self.get_feature_by_fid(layer, fid_to_delete, None)
            feat_keep, _ = self.get_feature_by_fid(layer, fid_to_keep, None) if fid_to_keep is not None else (None, layer)

            if not feat_del or not feat_del.isValid():
                QMessageBox.warning(None, "Warning", f"A feição duplicada FID {fid_to_delete} já não existe na camada.")
                return

            if fid_to_keep is not None:
                if not feat_keep or not feat_keep.isValid():
                    QMessageBox.warning(None, "Warning", f"A feição principal FID {fid_to_keep} não foi encontrada. Operação cancelada para evitar perda do polígono.")
                    return
                if int(feat_del.id()) == int(feat_keep.id()):
                    QMessageBox.warning(None, "Warning", "Operação cancelada: os dois IDs referem-se à mesma feição.")
                    return

            if not layer.isEditable():
                layer.startEditing()

            pk_idxs = set()
            try:
                if hasattr(layer, 'dataProvider') and layer.dataProvider():
                    pk_idxs = set(layer.dataProvider().pkAttributeIndexes())
            except Exception as _exc:
                _ignore_exc(_exc)

            if feat_keep and feat_keep.isValid():
                fid_keep_int = int(feat_keep.id())
                attrs_keep = list(feat_keep.attributes())

                # Apply any manual per-row copied values from AttributeCompareDialog
                if custom_keep_attrs is not None and modified_idxs:
                    for idx in modified_idxs:
                        if idx in pk_idxs:
                            continue
                        if 0 <= idx < len(custom_keep_attrs):
                            val_new = custom_keep_attrs[idx]
                            layer.changeAttributeValue(fid_keep_int, idx, val_new)
                            if idx < len(attrs_keep):
                                attrs_keep[idx] = val_new

                # Merge remaining missing (NULL/empty) fields from deleted feature
                if merge_attrs:
                    attrs_del = list(custom_del_attrs) if custom_del_attrs is not None else list(feat_del.attributes())
                    for idx, val in enumerate(attrs_del):
                        if idx in pk_idxs:
                            continue
                        if val is not None and str(val).strip() != '' and str(val) != 'NULL':
                            cur_val = attrs_keep[idx] if idx < len(attrs_keep) else None
                            if cur_val is None or str(cur_val).strip() == '' or str(cur_val) == 'NULL':
                                layer.changeAttributeValue(fid_keep_int, idx, val)

            del_id = int(feat_del.id())
            self.safe_delete_feature(layer, del_id)
            if layer.commitChanges():
                layer.triggerRepaint()

            msg = f"Duplicate feature FID {del_id} successfully removed."
            if fid_to_keep is not None:
                msg += f" Feature FID {fid_to_keep} preserved."
            if merge_attrs or (modified_idxs and len(modified_idxs) > 0):
                msg += " Atributos atualizados."

            QMessageBox.information(None, "Success", msg)
            self.mark_as_fixed(err, "👑 Remover Duplicado")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao remover feição duplicada: {e}")

    def extract_singlepart_geometries(self, geom):
        parts = []
        if not geom or geom.isEmpty():
            return parts
        try:
            if geom.isMultipart():
                for part in geom.constParts():
                    if part:
                        p_geom = QgsGeometry(part.clone())
                        if p_geom and not p_geom.isEmpty():
                            parts.append(p_geom)
        except Exception as _exc:
            _ignore_exc(_exc)
        if len(parts) <= 1:
            try:
                g_type = geom.type()
                if g_type == QgsWkbTypes.GeometryType.LineGeometry:
                    mpl = geom.asMultiPolyline()
                    if mpl and len(mpl) > 1:
                        parts = [QgsGeometry.fromPolylineXY(sub) for sub in mpl if sub and len(sub) >= 2]
                elif g_type == QgsWkbTypes.GeometryType.PolygonGeometry:
                    poly_parts = self.extract_all_polygons(geom)
                    if poly_parts and len(poly_parts) > 1:
                        parts = poly_parts
                elif g_type == QgsWkbTypes.GeometryType.PointGeometry:
                    mpt = geom.asMultiPoint()
                    if mpt and len(mpt) > 1:
                        parts = [QgsGeometry.fromPointXY(p) for p in mpt]
            except Exception as _exc:
                _ignore_exc(_exc)
        return parts

    def find_matching_multipart_index(self, parts, target_geom, fallback_idx=None):
        if not parts:
            return -1
        if target_geom and not target_geom.isEmpty():
            # 1. Exact geometry match
            for i, p in enumerate(parts):
                try:
                    if p.equals(target_geom):
                        return i
                except Exception as _exc:
                    _ignore_exc(_exc)
            # 2. Closest centroid + length/area match
            best_i = -1
            best_score = 1e18
            try:
                t_cent = target_geom.centroid()
                tx, ty = self.get_xy(t_cent) if (t_cent and not t_cent.isEmpty()) else (None, None)
                t_len = target_geom.length()
                t_area = target_geom.area()
                if tx is not None and ty is not None:
                    for i, p in enumerate(parts):
                        p_cent = p.centroid()
                        px, py = self.get_xy(p_cent) if (p_cent and not p_cent.isEmpty()) else (None, None)
                        if px is not None and py is not None:
                            dist = math.hypot(px - tx, py - ty)
                            score = dist + abs(p.length() - t_len) + abs(p.area() - t_area)
                            if score < best_score:
                                best_score = score
                                best_i = i
                    if best_i >= 0 and best_score < 1.0:
                        return best_i
            except Exception as _exc:
                _ignore_exc(_exc)
        if fallback_idx is not None and 0 <= fallback_idx < len(parts):
            return fallback_idx
        return -1

    def combine_remaining_singleparts(self, layer, remaining_parts):
        if not remaining_parts:
            return QgsGeometry()
        if len(remaining_parts) == 1:
            return remaining_parts[0]
        try:
            g_comb = QgsGeometry.collectGeometry(remaining_parts)
            if g_comb and not g_comb.isEmpty():
                return g_comb
        except Exception as _exc:
            _ignore_exc(_exc)
        g_comb = QgsGeometry(remaining_parts[0])
        for p in remaining_parts[1:]:
            g_comb = g_comb.combine(p)
        return g_comb

    def fix_multipart_feature(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            err_geom = err.get('geom')

            feat, layer = self.get_feature_by_fid(layer_in, fid_in, err_geom)
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, "Warning", f"Feição multi-partes (FID {fid_in}) não encontrada na camada.")
                return False

            fid = feat.id()
            g = feat.geometry()
            parts = self.extract_singlepart_geometries(g)

            if len(parts) <= 1:
                if show_popup:
                    QMessageBox.information(None, "Info", f"A feição FID {fid} já possui apenas 1 parte.")
                return False

            if not layer.isEditable():
                layer.startEditing()

            pk_idxs = set()
            try:
                if hasattr(layer, 'dataProvider') and layer.dataProvider():
                    pk_idxs = set(layer.dataProvider().pkAttributeIndexes())
            except Exception as _exc:
                _ignore_exc(_exc)

            orig_attrs = list(feat.attributes())

            # Check if this error identifies a specific part (e.g. MultiLineString per-part error)
            match_idx = -1
            if 'part_idx' in err or (err_geom and not err_geom.isEmpty() and not err_geom.equals(g)):
                match_idx = self.find_matching_multipart_index(parts, err_geom, err.get('part_idx'))

            is_pt_lyr = self.is_point_layer(layer)
            pt_layer_is_multi = is_pt_lyr and hasattr(layer, 'wkbType') and QgsWkbTypes.isMultiType(layer.wkbType())

            def _prep_pt_geom(geom_in):
                g_out = QgsGeometry(geom_in)
                if pt_layer_is_multi and g_out and not g_out.isEmpty() and not g_out.isMultipart():
                    g_out.convertToMultiType()
                return g_out

            sibling_resolved = False
            if match_idx >= 0 and len(parts) > 1:
                # Isolate ONLY the selected part into a new singlepart feature, keeping remaining parts on original feature
                isolated_part = parts.pop(match_idx)
                rem_geom = self.combine_remaining_singleparts(layer, parts)
                if is_pt_lyr:
                    rem_geom = _prep_pt_geom(rem_geom)
                    isolated_part = _prep_pt_geom(isolated_part)
                    if len(parts) == 1:
                        sibling_resolved = True
                layer.changeGeometry(fid, rem_geom)

                new_f = QgsFeature(layer.fields())
                attrs = list(orig_attrs)
                for pk_i in pk_idxs:
                    if 0 <= pk_i < len(attrs):
                        attrs[pk_i] = None
                new_f.setAttributes(attrs)
                new_f.setGeometry(isolated_part)
                layer.addFeature(new_f)
                msg_ok = f"Parte isolada com sucesso como feição Singlepart! A feição original (FID {fid}) manteve {len(parts)} parte(s) restante(s)."
            else:
                # Full feature split (e.g. MultiPolygon whole feature)
                g0 = _prep_pt_geom(parts[0]) if is_pt_lyr else parts[0]
                layer.changeGeometry(fid, g0)
                for p in parts[1:]:
                    new_f = QgsFeature(layer.fields())
                    attrs = list(orig_attrs)
                    for pk_i in pk_idxs:
                        if 0 <= pk_i < len(attrs):
                            attrs[pk_i] = None
                    new_f.setAttributes(attrs)
                    gp = _prep_pt_geom(p) if is_pt_lyr else p
                    new_f.setGeometry(gp)
                    layer.addFeature(new_f)
                if is_pt_lyr:
                    sibling_resolved = True
                    geom_label = "MultiPoint"
                elif self.is_line_layer(layer):
                    geom_label = "MultiLineString"
                else:
                    geom_label = "MultiPolygon"
                msg_ok = f"Feição {geom_label} (FID {fid}) desagrupada em {len(parts)} feições simples (Singlepart)!"

            c = layer.commitChanges()
            if c:
                layer.triggerRepaint()
                if sibling_resolved and is_pt_lyr:
                    for e_sib in getattr(self, 'all_errors', []):
                        if e_sib is not err and e_sib.get('layer_a') == layer and e_sib.get('f1_id') == fid and self.get_normalized_category(e_sib) == 'multipart':
                            self.mark_as_fixed_batch(e_sib, "🧩 Split into Singlepart")
                self.mark_as_fixed(err, "🧩 Split into Singlepart", show_popup=False, refresh_ui=refresh_ui)
                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()
                if show_popup:
                    QMessageBox.information(None, "Success", msg_ok)
                return True
            else:
                if show_popup:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar a separação em Singlepart no QGIS.")
                return False
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, "Error", f"Falha ao desagrupar feição multi-partes: {e}")
            return False

    def fix_collinear_vertices(self, err):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            err_geom = err.get('geom')
            feat, layer = self.get_feature_by_fid(layer_in, fid_in, err_geom)
            if feat and feat.isValid() and is_valid_qgis_obj(layer):
                fid = feat.id()
                crs = layer.crs() if hasattr(layer, 'crs') else None
                is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
                eps_simp = 1e-7 if is_geo else 0.001

                is_line = self.is_line_layer(layer)
                if is_line:
                    node_to_fids = {}
                    for f_n in layer.getFeatures():
                        rg = f_n.geometry()
                        if rg and not rg.isEmpty():
                            g2d_n = self.make_2d_line_geom(rg)
                            if g2d_n and not g2d_n.isEmpty():
                                for v_n in g2d_n.vertices():
                                    k_n = (round(v_n.x(), 4), round(v_n.y(), 4))
                                    if k_n not in node_to_fids:
                                        node_to_fids[k_n] = set()
                                    node_to_fids[k_n].add(f_n.id())

                    g2d = self.make_2d_line_geom(feat.geometry())
                    clean_g = self.clean_and_purify_line_senior(g2d, fid, node_to_fids, eps=eps_simp)
                else:
                    clean_g = self.clean_and_purify_polygon_vertices(feat.geometry(), layer)

                if clean_g and not clean_g.isEmpty():
                    if not layer.isEditable():
                        layer.startEditing()
                    layer.changeGeometry(fid, clean_g)
                    c = layer.commitChanges()
                    if c:
                        layer.triggerRepaint()
                        QMessageBox.information(None, "Success", f"Vértices redundantes da Feature FID {fid} purificados com sucesso!")
                        self.mark_as_fixed(err, "⚡ Purificar Vértices")
                    else:
                        QMessageBox.critical(None, "Error", "Could not save changes to the layer.")
                else:
                    QMessageBox.warning(None, "Warning", f"Não foi possível simplificar a geometria da Feature FID {fid} mantendo a validade.")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao purificar vértices: {e}")

    def fix_gap_create_feature(self, err):
        try:
            self.save_error_backup(err)
            layer = err['layer_a']
            layer.startEditing()
            feat = QgsFeature(layer.fields())
            feat.setGeometry(err['geom'])
            if layer.addFeature(feat):
                layer.commitChanges()
                QMessageBox.information(None, "Success", "New feature created from the gap!")
                self.mark_as_fixed(err, "➕ Create Feature in Gap")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao criar feição: {e}")

    def fix_gap_merge_largest_boundary(self, err):
        try:
            self.save_error_backup(err)
            layer = err['layer_a']
            gap_geom = err['geom']
            best_feat = None
            max_len = 0.0

            for feat in layer.getFeatures():
                g = self.make_valid_polygon_geom(feat.geometry())
                if g and g.intersects(gap_geom):
                    inter_boundary = g.intersection(gap_geom).length()
                    if inter_boundary > max_len:
                        max_len = inter_boundary
                        best_feat = feat

            if best_feat:
                layer.startEditing()
                new_geom = self.clean_and_purify_polygon(best_feat.geometry().combine(gap_geom), layer)
                layer.changeGeometry(best_feat.id(), new_geom)
                layer.commitChanges()
                QMessageBox.information(None, "Success", f"Lacuna fundida com a Feature FID {best_feat.id()}.")
                self.mark_as_fixed(err, "🔗 Merge Maior Borda")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao fundir lacuna: {e}")

    def fix_gap_merge_selected(self, err):
        try:
            self.save_error_backup(err)
            layer = err['layer_a']
            selected_ids = layer.selectedFeatureIds()
            if not selected_ids:
                QMessageBox.warning(None, "Warning", "Please select a feature on the map first.")
                return

            target_id = list(selected_ids)[0]
            feat = layer.getFeature(target_id)
            if feat.isValid():
                layer.startEditing()
                new_geom = self.clean_and_purify_polygon(feat.geometry().combine(err['geom']), layer)
                layer.changeGeometry(feat.id(), new_geom)
                layer.commitChanges()
                QMessageBox.information(None, "Success", f"Lacuna fundida com a Feição selecionada (FID {target_id}).")
                self.mark_as_fixed(err, "👆 Merge Selected Feature")
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao fundir lacuna: {e}")

    def fix_overlap_subtract_selected(self, err):
        try:
            self.save_error_backup(err)
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', self.current_layer_a)

            selected_a = list(layer_a.selectedFeatureIds()) if (layer_a and hasattr(layer_a, 'selectedFeatureIds')) else []
            selected_b = list(layer_b.selectedFeatureIds()) if (layer_b and layer_b != layer_a and hasattr(layer_b, 'selectedFeatureIds')) else []

            target_layer = None
            target_id = None

            if selected_a:
                target_layer = layer_a
                target_id = selected_a[0]
            elif selected_b:
                target_layer = layer_b
                target_id = selected_b[0]
            else:
                QMessageBox.warning(None, "Warning", "Selecione primeiro no mapa a feição da qual deseja subtrair a área.")
                return

            self.fix_overlap_subtract(err, layer=target_layer, target_fid=target_id, action_type='subtract')
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao subtrair feição selecionada: {e}")

    def fix_overlap_merge_selected(self, err):
        try:
            self.save_error_backup(err)
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', self.current_layer_a)

            selected_a = list(layer_a.selectedFeatureIds()) if (layer_a and hasattr(layer_a, 'selectedFeatureIds')) else []
            selected_b = list(layer_b.selectedFeatureIds()) if (layer_b and layer_b != layer_a and hasattr(layer_b, 'selectedFeatureIds')) else []

            target_layer = None
            target_id = None

            if selected_a:
                target_layer = layer_a
                target_id = selected_a[0]
            elif selected_b:
                target_layer = layer_b
                target_id = selected_b[0]
            else:
                QMessageBox.warning(None, "Warning", "Selecione primeiro no mapa a feição à qual deseja fundir (Merge) a área de sobreposição.")
                return

            fid_a = err.get('f1_id')
            fid_b = err.get('f2_id')

            target_fid = target_id
            if target_fid == fid_a:
                other_layer, other_fid = layer_b, fid_b
            elif target_fid == fid_b:
                other_layer, other_fid = layer_a, fid_a
            else:
                other_layer = layer_b if target_layer == layer_a else layer_a
                other_fid = fid_b if target_id == fid_a else fid_a

            if not other_layer or other_fid is None:
                QMessageBox.warning(None, "Warning", "Could not identify the adjacent feature for the overlap.")
                return

            self.fix_overlap_subtract(err, layer=other_layer, target_fid=other_fid, action_type='merge')
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao efetuar Merge com feição selecionada: {e}")

    def fix_overlap_subtract(self, err, layer, target_fid, action_type='subtract'):
        try:
            self.save_error_backup(err)
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', self.current_layer_a)
            fid_a = err.get('f1_id')
            fid_b = err.get('f2_id')
            inter_geom = err.get('geom')

            if not inter_geom or inter_geom.isEmpty():
                return

            if target_fid == fid_a:
                target_layer, target_fid = layer_a, fid_a
                other_layer, other_fid = layer_b, fid_b
            else:
                target_layer, target_fid = layer_b, fid_b
                other_layer, other_fid = layer_a, fid_a

            feat_target = target_layer.getFeature(target_fid) if target_layer else None
            feat_other = other_layer.getFeature(other_fid) if (other_layer and other_fid is not None) else None

            if not feat_target or not feat_target.isValid():
                return

            g_target = self.make_valid_polygon_geom(feat_target.geometry())
            g_other = self.make_valid_polygon_geom(feat_other.geometry()) if (feat_other and feat_other.isValid()) else None

            is_duplicate = False
            if g_target and g_other:
                area_t = g_target.area()
                area_o = g_other.area()
                inter_area = inter_geom.area()
                if area_t > 0 and area_o > 0:
                    if (inter_area / area_t > 0.98) and (inter_area / area_o > 0.98):
                        is_duplicate = True

            target_layer.startEditing()
            if other_layer and other_layer != target_layer:
                other_layer.startEditing()

            if is_duplicate:
                self.safe_delete_feature(target_layer, target_fid)
                target_layer.commitChanges()
                if other_layer and other_layer != target_layer:
                    other_layer.commitChanges()
                QMessageBox.information(None, "Success", f"Feições duplicadas idênticas detetadas. A feição em excesso (FID {target_fid}) foi removida.")
                self.mark_as_fixed(err, "✂️ Subtract Overlap" if action_type == "subtract" else "🔗 Merge Overlap")
                return

            if action_type == 'subtract':
                # SUBTRAIR DA FEIÇÃO SELECIONADA (target_fid):
                # Recorta a feição selecionada (target) diretamente pela geometria total da feição sobreposta (other)
                # Garantindo ZERO restos ou réstias do polígono sobreposto no interior da feição selecionada.
                raw_diff = g_target.difference(g_other if g_other else inter_geom)
                new_g_target = self.clean_and_purify_polygon(raw_diff, target_layer, min_area_m2=0.0001, max_hole_area_m2=0.0)

                if new_g_target and not new_g_target.isEmpty() and self.get_area_m2(new_g_target, target_layer) > 0:
                    target_layer.changeGeometry(target_fid, new_g_target)
                else:
                    self.safe_delete_feature(target_layer, target_fid)

                # Outra feição (other) mantém a sua geometria intacta sem alteração

            else:
                # MERGE COM A FEIÇÃO SELECIONADA (other_fid = feição selecionada que absorve):
                # A feição selecionada (other) absorve a sobreposição
                raw_combine = g_other.combine(inter_geom) if g_other else inter_geom
                merged_g_other = self.clean_and_purify_polygon(raw_combine, other_layer, min_area_m2=0.0001, max_hole_area_m2=0.0)
                if not merged_g_other or merged_g_other.isEmpty():
                    merged_g_other = g_other

                other_layer.changeGeometry(other_fid, merged_g_other)

                # A feição adjacente (target) perde a sobreposição e é RECORTADA PELA FEIÇÃO SELECIONADA DISSOLVIDA
                raw_diff_target = g_target.difference(merged_g_other)
                new_g_target = self.clean_and_purify_polygon(raw_diff_target, target_layer, min_area_m2=0.0001, max_hole_area_m2=0.0)

                if new_g_target and not new_g_target.isEmpty() and self.get_area_m2(new_g_target, target_layer) > 0:
                    target_layer.changeGeometry(target_fid, new_g_target)
                else:
                    self.safe_delete_feature(target_layer, target_fid)

            c1 = target_layer.commitChanges()
            c2 = True
            if other_layer and other_layer != target_layer:
                c2 = other_layer.commitChanges()

            if not c1 or not c2:
                QMessageBox.critical(None, "Write Error", "Could not save changes to the layer. Please check if the file is not read-only.")
                return

            if action_type == 'merge':
                QMessageBox.information(None, "Success", f"Sobreposição fundida (Merge) na feição selecionada (FID {other_fid}) e recortada da feição adjacente (FID {target_fid}) com precisão absoluta!")
            else:
                QMessageBox.information(None, "Success", f"Sobreposição subtraída da feição FID {target_fid} e mantida na feição contígua (FID {other_fid}) com corte perfeito!")

            self.mark_as_fixed(err)

        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao processar sobreposição: {e}")

    def fix_overlap_create_feature(self, err):
        try:
            self.save_error_backup(err)
            layer_a = err.get('layer_a', self.current_layer_a)
            layer_b = err.get('layer_b', self.current_layer_a)
            fid_a = err.get('f1_id')
            fid_b = err.get('f2_id')
            inter_geom = err.get('geom')

            if not inter_geom or inter_geom.isEmpty():
                return

            feat_a = layer_a.getFeature(fid_a) if fid_a is not None else None
            feat_b = layer_b.getFeature(fid_b) if fid_b is not None else None

            g_a = self.make_valid_polygon_geom(feat_a.geometry()) if (feat_a and feat_a.isValid()) else None
            g_b = self.make_valid_polygon_geom(feat_b.geometry()) if (feat_b and feat_b.isValid()) else None

            layer_a.startEditing()
            if layer_b != layer_a:
                layer_b.startEditing()

            if feat_a and feat_a.isValid() and g_a:
                raw_diff_a = g_a.difference(inter_geom)
                new_g_a = self.clean_and_purify_polygon(raw_diff_a, layer_a)
                if new_g_a and not new_g_a.isEmpty() and new_g_a.area() > 0:
                    layer_a.changeGeometry(fid_a, new_g_a)
                else:
                    self.safe_delete_feature(layer_a, fid_a)

            if feat_b and feat_b.isValid() and g_b:
                raw_diff_b = g_b.difference(inter_geom)
                new_g_b = self.clean_and_purify_polygon(raw_diff_b, layer_b)
                if new_g_b and not new_g_b.isEmpty() and new_g_b.area() > 0:
                    layer_b.changeGeometry(fid_b, new_g_b)
                else:
                    self.safe_delete_feature(layer_b, fid_b)

            new_feat = QgsFeature(layer_a.fields())
            new_feat.setGeometry(inter_geom)
            layer_a.addFeature(new_feat)

            layer_a.commitChanges()
            if layer_b != layer_a:
                layer_b.commitChanges()

            QMessageBox.information(None, "Success", "Nova feição criada no espaço da sobreposição. As partes restantes de ambas as feições foram preservadas.")
            self.mark_as_fixed(err, "➕ Create Feature in Overlap")

        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao criar feição a partir da sobreposição: {e}")

    def batch_fix_gaps(self, target_errors=None, mode='merge_selected', show_confirm=True, refresh_ui=True):
        try:
            if not target_errors:
                if show_confirm:
                    QMessageBox.information(None, "Info", "No pending gap issues found matching current selection.")
                return 0

            layer = target_errors[0].get('layer_a', getattr(self, 'current_layer_a', None))
            if not is_valid_qgis_obj(layer):
                QMessageBox.warning(None, "Warning", "Please select a valid vector layer.")
                return 0

            crs = layer.crs() if hasattr(layer, 'crs') else None
            is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
            touch_tol = 1e-5 if is_geo else 0.01

            if mode == 'merge_selected':
                selected_ids = list(layer.selectedFeatureIds()) if hasattr(layer, 'selectedFeatureIds') else []
                if not selected_ids:
                    QMessageBox.warning(None, "Warning", "Selecione primeiro no mapa o polígono com o qual deseja fundir os gaps selecionados.")
                    return 0

                target_id = selected_ids[0]
                target_feat = layer.getFeature(target_id)
                if not target_feat or not target_feat.isValid():
                    QMessageBox.warning(None, "Warning", f"Feição selecionada (FID {target_id}) inválida ou não encontrada.")
                    return 0

                g_target = self.make_valid_polygon_geom(target_feat.geometry())
                if not g_target or g_target.isEmpty():
                    return 0

                # Strict check: ALL selected gaps must touch/border the SAME selected polygon
                for err in target_errors:
                    gap_geom = err.get('geom')
                    if not gap_geom or gap_geom.isEmpty():
                        QMessageBox.warning(None, "Operação Cancelada", "Um dos gaps selecionados possui geometria vazia.")
                        return 0
                    touches = False
                    try:
                        if g_target.intersects(gap_geom) or g_target.distance(gap_geom) <= touch_tol:
                            touches = True
                    except Exception as _exc:
                        _ignore_exc(_exc)
                    if not touches:
                        QMessageBox.warning(
                            None,
                            "Operação Cancelada",
                            f"Nem todos os {len(target_errors)} gaps selecionados fazem fronteira com o mesmo polígono selecionado (FID {target_id}).\n\n"
                            "A resolução em grupo por polígono só é permitida quando todos os gaps selecionados pertencem ao mesmo polígono."
                        )
                        return 0

                if show_confirm:
                    reply = QMessageBox.question(
                        None,
                        "Confirm Group Gap Merge",
                        f"Fundir os {len(target_errors)} gap(s) selecionados no polígono FID {target_id}?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                    )
                    if reply != QMessageBox.StandardButton.Yes:
                        return 0

                for err in target_errors:
                    self.save_error_backup(err)

                combined_geom = g_target
                for err in target_errors:
                    gap_geom = err.get('geom')
                    if gap_geom and not gap_geom.isEmpty():
                        combined_geom = combined_geom.combine(gap_geom)

                new_geom = self.clean_and_purify_polygon(combined_geom, layer)
                if not new_geom or new_geom.isEmpty():
                    QMessageBox.warning(None, "Warning", "Não foi possível gerar a geometria fundida.")
                    return 0

                if not layer.isEditable():
                    layer.startEditing()
                layer.changeGeometry(target_id, new_geom)
                c = layer.commitChanges()
                if not c:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar as alterações no QGIS.")
                    return 0

                layer.triggerRepaint()
                for err in target_errors:
                    self.mark_as_fixed_batch(err, "👆 Merge Selected Feature")

                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()

                if show_confirm:
                    QMessageBox.information(None, "Success", f"👆 {len(target_errors)} gap(s) fundidos com sucesso no polígono FID {target_id}!")
                return len(target_errors)

            elif mode == 'merge_longest':
                if show_confirm:
                    reply = QMessageBox.question(
                        None,
                        "Confirm Group Gap Merge (Longest Boundary)",
                        f"Fundir os {len(target_errors)} gap(s) selecionados com os respetivos vizinhos de maior borda?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                    )
                    if reply != QMessageBox.StandardButton.Yes:
                        return 0

                feats_cache = {f.id(): self.make_valid_polygon_geom(f.geometry()) for f in layer.getFeatures()}
                updates = {}
                fixed_errs = []

                for err in target_errors:
                    self.save_error_backup(err)
                    gap_geom = err.get('geom')
                    if not gap_geom or gap_geom.isEmpty():
                        continue
                    best_fid = None
                    max_len = 0.0
                    for fid_k, g_k in feats_cache.items():
                        if g_k and g_k.intersects(gap_geom):
                            try:
                                inter_len = g_k.intersection(gap_geom).length()
                                if inter_len > max_len:
                                    max_len = inter_len
                                    best_fid = fid_k
                            except Exception as _exc:
                                _ignore_exc(_exc)
                    if best_fid is not None:
                        base_g = updates.get(best_fid, feats_cache[best_fid])
                        updates[best_fid] = base_g.combine(gap_geom)
                        fixed_errs.append(err)

                if not updates:
                    return 0

                if not layer.isEditable():
                    layer.startEditing()
                for fid_u, g_u in updates.items():
                    clean_g = self.clean_and_purify_polygon(g_u, layer)
                    if clean_g and not clean_g.isEmpty():
                        layer.changeGeometry(fid_u, clean_g)
                c = layer.commitChanges()
                if not c:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar as alterações no QGIS.")
                    return 0

                layer.triggerRepaint()
                for err in fixed_errs:
                    self.mark_as_fixed_batch(err, "🔗 Merge Maior Borda")

                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()

                if show_confirm:
                    QMessageBox.information(None, "Success", f"🔗 {len(fixed_errs)} gap(s) fundidos com sucesso!")
                return len(fixed_errs)

            elif mode == 'create_feature':
                if show_confirm:
                    reply = QMessageBox.question(
                        None,
                        "Confirm Group Fill Gaps",
                        f"Criar novas feições para os {len(target_errors)} gap(s) selecionados?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                    )
                    if reply != QMessageBox.StandardButton.Yes:
                        return 0

                if not layer.isEditable():
                    layer.startEditing()

                fixed_errs = []
                for err in target_errors:
                    self.save_error_backup(err)
                    gap_geom = err.get('geom')
                    if not gap_geom or gap_geom.isEmpty():
                        continue
                    feat = QgsFeature(layer.fields())
                    feat.setGeometry(gap_geom)
                    if layer.addFeature(feat):
                        fixed_errs.append(err)

                c = layer.commitChanges()
                if not c:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar as novas feições no QGIS.")
                    return 0

                layer.triggerRepaint()
                for err in fixed_errs:
                    self.mark_as_fixed_batch(err, "➕ Create Feature in Gap")

                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()

                if show_confirm:
                    QMessageBox.information(None, "Success", f"➕ {len(fixed_errs)} nova(s) feição(ões) criada(s) a partir dos gaps!")
                return len(fixed_errs)

            return 0
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao resolver gaps em grupo: {e}")
            return 0

    def batch_fix_overlaps(self, target_errors=None, mode='subtract', show_confirm=True, refresh_ui=True):
        try:
            if not target_errors:
                if show_confirm:
                    QMessageBox.information(None, "Info", "No pending overlap issues found matching current selection.")
                return 0

            if mode in ('subtract', 'merge'):
                layer_a0 = target_errors[0].get('layer_a', getattr(self, 'current_layer_a', None))
                layer_b0 = target_errors[0].get('layer_b', layer_a0)

                selected_a = list(layer_a0.selectedFeatureIds()) if (is_valid_qgis_obj(layer_a0) and hasattr(layer_a0, 'selectedFeatureIds')) else []
                selected_b = list(layer_b0.selectedFeatureIds()) if (is_valid_qgis_obj(layer_b0) and layer_b0 != layer_a0 and hasattr(layer_b0, 'selectedFeatureIds')) else []

                if selected_a:
                    target_layer = layer_a0
                    target_id = selected_a[0]
                elif selected_b:
                    target_layer = layer_b0
                    target_id = selected_b[0]
                else:
                    msg_sel = "Selecione primeiro no mapa o polígono do qual deseja subtrair as sobreposições." if mode == 'subtract' else "Selecione primeiro no mapa o polígono no qual deseja fundir (Merge) as sobreposições."
                    QMessageBox.warning(None, "Warning", msg_sel)
                    return 0

                # Strict check: ALL selected overlaps must involve the SAME selected polygon (target_layer, target_id)
                pairs_info = []
                for err in target_errors:
                    la = err.get('layer_a', getattr(self, 'current_layer_a', None))
                    lb = err.get('layer_b', la)
                    fa = err.get('f1_id')
                    fb = err.get('f2_id')
                    inter_geom = err.get('geom')
                    if not inter_geom or inter_geom.isEmpty():
                        continue

                    if la == target_layer and fa == target_id:
                        pairs_info.append((err, lb, fb, inter_geom))
                    elif lb == target_layer and fb == target_id:
                        pairs_info.append((err, la, fa, inter_geom))
                    else:
                        QMessageBox.warning(
                            None,
                            "Operação Cancelada",
                            f"Nem todas as {len(target_errors)} sobreposições selecionadas pertencem ao mesmo polígono selecionado (FID {target_id}).\n\n"
                            "A resolução em grupo só é permitida quando todas as sobreposições selecionadas envolvem o mesmo polígono."
                        )
                        return 0

                if not pairs_info:
                    return 0

                if show_confirm:
                    if mode == 'subtract':
                        title = "Confirm Group Overlap Subtract"
                        msg = f"Subtrair as {len(pairs_info)} sobreposição(ões) selecionadas do polígono FID {target_id}?"
                    else:
                        title = "Confirm Group Overlap Merge"
                        msg = f"Fundir (Merge) as {len(pairs_info)} sobreposição(ões) selecionadas no polígono FID {target_id} e recortar dos polígonos adjacentes?"
                    reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                    if reply != QMessageBox.StandardButton.Yes:
                        return 0

                feat_target = target_layer.getFeature(target_id)
                if not feat_target or not feat_target.isValid():
                    return 0
                g_target = self.make_valid_polygon_geom(feat_target.geometry())
                if not g_target or g_target.isEmpty():
                    return 0

                for err, _, _, _ in pairs_info:
                    self.save_error_backup(err)

                edited_layers = {target_layer}
                if not target_layer.isEditable():
                    target_layer.startEditing()

                if mode == 'subtract':
                    curr_g_target = g_target
                    for err, other_layer, other_fid, inter_geom in pairs_info:
                        g_other = None
                        if is_valid_qgis_obj(other_layer) and other_fid is not None:
                            f_other = other_layer.getFeature(other_fid)
                            if f_other and f_other.isValid():
                                g_other = self.make_valid_polygon_geom(f_other.geometry())
                        curr_g_target = curr_g_target.difference(g_other if g_other else inter_geom)

                    new_g_target = self.clean_and_purify_polygon(curr_g_target, target_layer, min_area_m2=0.0001, max_hole_area_m2=0.0)
                    if new_g_target and not new_g_target.isEmpty() and self.get_area_m2(new_g_target, target_layer) > 0:
                        target_layer.changeGeometry(target_id, new_g_target)
                    else:
                        self.safe_delete_feature(target_layer, target_id)

                    action_label = "✂️ Subtract Overlap"
                else:
                    # mode == 'merge': target_id absorbs all overlaps, and each adjacent feature is cut by merged target
                    curr_g_target = g_target
                    for _, _, _, inter_geom in pairs_info:
                        curr_g_target = curr_g_target.combine(inter_geom)
                    merged_g_target = self.clean_and_purify_polygon(curr_g_target, target_layer, min_area_m2=0.0001, max_hole_area_m2=0.0)
                    if not merged_g_target or merged_g_target.isEmpty():
                        merged_g_target = g_target
                    target_layer.changeGeometry(target_id, merged_g_target)

                    adj_geoms = {}
                    for err, other_layer, other_fid, inter_geom in pairs_info:
                        if not is_valid_qgis_obj(other_layer) or other_fid is None:
                            continue
                        if other_layer not in edited_layers:
                            if not other_layer.isEditable():
                                other_layer.startEditing()
                            edited_layers.add(other_layer)
                        key_adj = (other_layer, other_fid)
                        if key_adj not in adj_geoms:
                            f_other = other_layer.getFeature(other_fid)
                            if f_other and f_other.isValid():
                                adj_geoms[key_adj] = self.make_valid_polygon_geom(f_other.geometry())

                    for (o_lyr, o_fid), g_adj in adj_geoms.items():
                        if not g_adj or g_adj.isEmpty():
                            continue
                        raw_diff = g_adj.difference(merged_g_target)
                        new_g_adj = self.clean_and_purify_polygon(raw_diff, o_lyr, min_area_m2=0.0001, max_hole_area_m2=0.0)
                        if new_g_adj and not new_g_adj.isEmpty() and self.get_area_m2(new_g_adj, o_lyr) > 0:
                            o_lyr.changeGeometry(o_fid, new_g_adj)
                        else:
                            self.safe_delete_feature(o_lyr, o_fid)

                    action_label = "🔗 Merge Overlap"

                all_ok = True
                for lyr in edited_layers:
                    if not lyr.commitChanges():
                        all_ok = False
                    else:
                        lyr.triggerRepaint()

                if not all_ok:
                    QMessageBox.critical(None, "Write Error", "Could not save changes to the layer.")
                    return 0

                for err, _, _, _ in pairs_info:
                    self.mark_as_fixed_batch(err, action_label)

                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()

                if show_confirm:
                    if mode == 'subtract':
                        QMessageBox.information(None, "Success", f"✂️ {len(pairs_info)} sobreposição(ões) subtraída(s) com sucesso do polígono FID {target_id}!")
                    else:
                        QMessageBox.information(None, "Success", f"🔗 {len(pairs_info)} sobreposição(ões) fundida(s) no polígono FID {target_id} e recortada(s) dos adjacentes!")
                return len(pairs_info)

            elif mode == 'create_feature':
                if show_confirm:
                    reply = QMessageBox.question(
                        None,
                        "Confirm Group Create Overlap Features",
                        f"Criar novas feições independentes para as {len(target_errors)} sobreposição(ões) selecionadas?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                    )
                    if reply != QMessageBox.StandardButton.Yes:
                        return 0

                edited_layers = set()
                fixed_errs = []
                for err in target_errors:
                    la = err.get('layer_a', getattr(self, 'current_layer_a', None))
                    lb = err.get('layer_b', la)
                    fa = err.get('f1_id')
                    fb = err.get('f2_id')
                    inter_geom = err.get('geom')
                    if not is_valid_qgis_obj(la) or not inter_geom or inter_geom.isEmpty():
                        continue

                    self.save_error_backup(err)
                    if la not in edited_layers:
                        if not la.isEditable():
                            la.startEditing()
                        edited_layers.add(la)
                    if is_valid_qgis_obj(lb) and lb not in edited_layers:
                        if not lb.isEditable():
                            lb.startEditing()
                        edited_layers.add(lb)

                    feat_a = la.getFeature(fa) if fa is not None else None
                    feat_b = lb.getFeature(fb) if (is_valid_qgis_obj(lb) and fb is not None) else None

                    if feat_a and feat_a.isValid():
                        g_a = self.make_valid_polygon_geom(feat_a.geometry())
                        if g_a:
                            new_g_a = self.clean_and_purify_polygon(g_a.difference(inter_geom), la)
                            if new_g_a and not new_g_a.isEmpty() and new_g_a.area() > 0:
                                la.changeGeometry(fa, new_g_a)
                            else:
                                self.safe_delete_feature(la, fa)

                    if feat_b and feat_b.isValid() and is_valid_qgis_obj(lb):
                        g_b = self.make_valid_polygon_geom(feat_b.geometry())
                        if g_b:
                            new_g_b = self.clean_and_purify_polygon(g_b.difference(inter_geom), lb)
                            if new_g_b and not new_g_b.isEmpty() and new_g_b.area() > 0:
                                lb.changeGeometry(fb, new_g_b)
                            else:
                                self.safe_delete_feature(lb, fb)

                    new_feat = QgsFeature(la.fields())
                    new_feat.setGeometry(inter_geom)
                    la.addFeature(new_feat)
                    fixed_errs.append(err)

                all_ok = True
                for lyr in edited_layers:
                    if not lyr.commitChanges():
                        all_ok = False
                    else:
                        lyr.triggerRepaint()

                if not all_ok:
                    QMessageBox.critical(None, "Write Error", "Could not save changes to the layer.")
                    return 0

                for err in fixed_errs:
                    self.mark_as_fixed_batch(err, "➕ Create Feature in Overlap")

                if refresh_ui:
                    self.clear_all_rubber_bands()
                    self.apply_error_filter()
                    if self.iface and self.iface.mapCanvas():
                        self.iface.mapCanvas().refresh()

                if show_confirm:
                    QMessageBox.information(None, "Success", f"➕ {len(fixed_errs)} nova(s) feição(ões) criada(s) a partir das sobreposições!")
                return len(fixed_errs)

            return 0
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Falha ao resolver sobreposições em grupo: {e}")
            return 0

    # --- Operações em Lote (Batch Fixes) ---
    def fix_point_snap_to_target(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            target_pt = err.get('target_pt')
            if not target_pt:
                if show_popup:
                    QMessageBox.warning(None, "Warning", "Não foi possível determinar um ponto de destino válido na Camada B.")
                return False

            feat, layer = self.get_feature_by_fid(layer_in, fid_in, err.get('geom'))
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, "Warning", f"Feição FID {fid_in} não encontrada.")
                return False

            fid = int(feat.id())
            if not layer.isEditable():
                layer.startEditing()

            new_geom = QgsGeometry.fromPointXY(target_pt)
            layer.changeGeometry(fid, new_geom)
            c = layer.commitChanges()
            if c:
                layer.triggerRepaint()
                self.mark_as_fixed(err, self.get_default_action_for_type(err), show_popup=False, refresh_ui=refresh_ui)
                if show_popup:
                    QMessageBox.information(None, "Success", f"Ponto FID {fid} alinhado com sucesso!")
                return True
            else:
                if show_popup:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar as alterações na camada.")
                return False
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, "Error", f"Falha ao alinhar ponto: {e}")
            return False

    def fix_point_delete(self, err, show_popup=True, refresh_ui=True):
        try:
            self.save_error_backup(err)
            layer_in = err.get('layer_a', getattr(self, 'current_layer_a', None))
            fid_in = err.get('f1_id')
            feat, layer = self.get_feature_by_fid(layer_in, fid_in, err.get('geom'))
            if not feat or not feat.isValid() or not is_valid_qgis_obj(layer):
                if show_popup:
                    QMessageBox.warning(None, "Warning", f"Feição FID {fid_in} não encontrada.")
                return False

            fid = int(feat.id())
            if not layer.isEditable():
                layer.startEditing()
            self.safe_delete_feature(layer, fid)
            c = layer.commitChanges()
            if c:
                layer.triggerRepaint()
                self.mark_as_fixed(err, "🗑️ Delete Point", show_popup=False, refresh_ui=refresh_ui)
                if show_popup:
                    QMessageBox.information(None, "Success", f"Ponto FID {fid} removido com sucesso!")
                return True
            else:
                if show_popup:
                    QMessageBox.critical(None, "Error", "Não foi possível gravar as alterações na camada.")
                return False
        except Exception as e:
            if show_popup:
                QMessageBox.critical(None, "Error", f"Falha ao remover ponto: {e}")
            return False

    def batch_fix_point_snap(self, target_errors=None, show_confirm=True):
        if not target_errors:
            return 0
        if show_confirm:
            reply = QMessageBox.question(
                None,
                "Confirm Group Snap / Move",
                f"Do you want to align/move all {len(target_errors)} selected point(s) to their target locations in Layer B?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0
        fixed_cnt = 0
        for e in target_errors:
            if self.fix_point_snap_to_target(e, show_popup=False, refresh_ui=False):
                fixed_cnt += 1
        self.clear_all_rubber_bands()
        self.apply_error_filter()
        if self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().refresh()
        QMessageBox.information(None, "Success", f"Successfully aligned {fixed_cnt} of {len(target_errors)} selected point(s)!")
        return fixed_cnt

    def batch_fix_point_delete(self, target_errors=None, show_confirm=True):
        if not target_errors:
            return 0
        if show_confirm:
            reply = QMessageBox.question(
                None,
                "Confirm Group Delete",
                f"Do you want to permanently delete all {len(target_errors)} selected point(s)?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0
        fixed_cnt = 0
        for e in target_errors:
            if self.fix_point_delete(e, show_popup=False, refresh_ui=False):
                fixed_cnt += 1
        self.clear_all_rubber_bands()
        self.apply_error_filter()
        if self.iface and self.iface.mapCanvas():
            self.iface.mapCanvas().refresh()
        QMessageBox.information(None, "Success", f"Successfully deleted {fixed_cnt} of {len(target_errors)} selected point(s)!")
        return fixed_cnt

    def batch_fix_invalid_geometries(self):
        if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
            QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
            return

        target_errors, is_selected_only = self.get_target_errors_for_batch('invalid_geometry')
        if not target_errors:
            QMessageBox.information(None, "Info", "No pending invalid geometry issues found matching current selection.")
            return

        if is_selected_only:
            title = "Confirm Batch Fix (Selected Items)"
            msg = f"Do you want to automatically apply makeValid() to the {len(target_errors)} SELECTED invalid feature(s)?"
        else:
            title = "Confirm Batch Fix (All Pending)"
            msg = f"No selection active. Do you want to automatically apply makeValid() to ALL {len(target_errors)} pending invalid feature(s) in the layer?"

        reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            fixed_count = 0
            self.current_layer_a.startEditing()
            for err in target_errors:
                try:
                    fid = err.get('f1_id')
                    if fid is None:
                        continue
                    feat = self.current_layer_a.getFeature(fid)
                    if feat and feat.isValid():
                        v_g = feat.geometry().makeValid()
                        v_g = self.clean_and_purify_polygon(v_g, self.current_layer_a)
                        if v_g and not v_g.isEmpty():
                            self.current_layer_a.changeGeometry(fid, v_g)
                            self.mark_as_fixed_batch(err, '🛠️ Batch MakeValid (OGC)')
                            fixed_count += 1
                except Exception as e:
                    print(f"Error in batch_fix_invalid_geometries: {e}")
            c = self.current_layer_a.commitChanges()
            if c:
                self.current_layer_a.triggerRepaint()
            self.clear_all_rubber_bands()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()
            if c:
                QMessageBox.information(None, "Success", f"Successfully repaired {fixed_count} invalid geometries!")
            else:
                QMessageBox.critical(None, "Error", "Could not save changes in QGIS.")


    def batch_fix_duplicates(self):
        if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
            QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
            return

        target_errors, is_selected_only = self.get_target_errors_for_batch('duplicate')
        if not target_errors:
            QMessageBox.information(None, "Info", "No pending duplicate feature issues found matching current selection.")
            return

        if is_selected_only:
            title = "Confirm Duplicate Removal (Selected Items)"
            msg = f"""Do you want to automatically remove the {len(target_errors)} SELECTED duplicate feature issue(s)?

The plugin will compare attribute tables and preserve the feature with the most complete data, merging missing attributes."""
        else:
            title = "Confirm Duplicate Removal (All Pending)"
            msg = f"""No selection active. Do you want to automatically remove ALL {len(target_errors)} pending duplicate feature issue(s) in the layer?

The plugin will compare attribute tables and preserve the feature with the most complete data, merging missing attributes."""

        reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            fixed_count = 0
            deleted_fids = set()
            self.current_layer_a.startEditing()

            for err in target_errors:
                try:
                    fid1 = err.get('f1_id')
                    fid2 = err.get('f2_id')

                    if fid1 is None or fid2 is None or fid1 in deleted_fids or fid2 in deleted_fids:
                        self.mark_as_fixed_batch(err, '👑 Batch Duplicate Removal')
                        continue

                    feat1 = self.current_layer_a.getFeature(fid1)
                    feat2 = self.current_layer_a.getFeature(fid2)

                    if not feat1 or not feat1.isValid() or not feat2 or not feat2.isValid():
                        continue

                    attrs1 = feat1.attributes()
                    attrs2 = feat2.attributes()

                    count1 = sum(1 for v in attrs1 if v is not None and str(v).strip() != '' and str(v) != 'NULL')
                    count2 = sum(1 for v in attrs2 if v is not None and str(v).strip() != '' and str(v) != 'NULL')

                    if count2 > count1:
                        fid_keep, fid_delete = fid2, fid1
                        attrs_keep, attrs_del = attrs2, attrs1
                    else:
                        fid_keep, fid_delete = fid1, fid2
                        attrs_keep, attrs_del = attrs1, attrs2

                    pk_idxs_batch = set()
                    try:
                        if hasattr(self.current_layer_a, 'dataProvider') and self.current_layer_a.dataProvider():
                            pk_idxs_batch = set(self.current_layer_a.dataProvider().pkAttributeIndexes())
                    except Exception as _exc:
                        _ignore_exc(_exc)
                    for idx, val in enumerate(attrs_del):
                        if idx in pk_idxs_batch:
                            continue
                        if val is not None and str(val).strip() != '' and str(val) != 'NULL':
                            cur_val = attrs_keep[idx] if idx < len(attrs_keep) else None
                            if cur_val is None or str(cur_val).strip() == '' or str(cur_val) == 'NULL':
                                self.current_layer_a.changeAttributeValue(fid_keep, idx, val)

                    if self.safe_delete_feature(self.current_layer_a, fid_delete):
                        deleted_fids.add(fid_delete)
                    self.mark_as_fixed_batch(err, '👑 Batch Duplicate Removal')
                    fixed_count += 1
                except Exception as e:
                    print(f"Error in batch_fix_duplicates: {e}")

            c = self.current_layer_a.commitChanges()
            self.clear_all_rubber_bands()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()
            if c:
                QMessageBox.information(None, "Success", f"Successfully resolved {fixed_count} duplicate feature issues with complete attribute preservation!")
            else:
                QMessageBox.critical(None, "Error", "Could not save duplicate removal changes in QGIS.")


    def batch_fix_pseudo_nodes(self, target_errors=None, show_confirm=True, refresh_ui=True):
        if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
            QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
            return 0

        if target_errors is None or isinstance(target_errors, bool):
            target_errors, is_selected_only = self.get_target_errors_for_batch('pseudo_node')

        if not target_errors:
            if show_confirm:
                QMessageBox.information(None, "Info", "No pending pseudo-node issues found matching current selection.")
            return 0

        if show_confirm:
            is_selected_only = (hasattr(self, 'chk_show_only_selected') and self.chk_show_only_selected.isChecked()) or (hasattr(self, 'table') and self.table and len(self.table.selectedItems()) > 0)
            if is_selected_only:
                title = "Confirm Pseudo-Node Dissolve (Selected Items)"
                msg = f"Do you want to dissolve and unify the {len(target_errors)} SELECTED pseudo-node issue(s)?"
            else:
                title = "Confirm Pseudo-Node Dissolve (All Pending)"
                msg = f"No selection active. Do you want to dissolve and unify ALL {len(target_errors)} pending pseudo-node issue(s) in the layer?"

            reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return 0

        layer = self.current_layer_a
        deleted_fids = set()
        fid_map = {}
        parts_map = {}

        if not layer.isEditable():
            layer.startEditing()

        fixed_count = 0

        for err in target_errors:
            try:
                raw_fid1 = err.get('f1_id')
                raw_fid2 = err.get('f2_id')
                err_geom = err.get('geom')

                if raw_fid1 is None:
                    continue

                fid1 = raw_fid1
                while fid1 in fid_map:
                    fid1 = fid_map[fid1]

                fid2 = raw_fid2
                if fid2 is not None:
                    while fid2 in fid_map:
                        fid2 = fid_map[fid2]

                if fid2 is None or fid1 == fid2:
                    if fid1 in deleted_fids:
                        continue
                    if fid1 not in parts_map:
                        f1 = layer.getFeature(int(fid1)) if hasattr(layer, 'getFeature') else None
                        if not f1 or not f1.isValid():
                            f1, _ = self.get_feature_by_fid(layer, fid1, err_geom)
                        if not f1 or not f1.isValid():
                            continue
                        parts_map[fid1] = self.extract_all_polyline_parts(f1.geometry())

                    parts1 = parts_map[fid1]
                    merged_parts = self.merge_polyline_parts(parts1)
                    parts_map[fid1] = merged_parts
                    g_clean = self.rebuild_line_geometry(layer, merged_parts)
                    layer.changeGeometry(int(fid1), g_clean)
                    self.mark_as_fixed_batch(err, '🔗 Dissolve Pseudo-Node')
                    fixed_count += 1
                    continue

                if fid1 in deleted_fids or fid2 in deleted_fids:
                    continue

                if fid1 not in parts_map:
                    f1 = layer.getFeature(int(fid1)) if hasattr(layer, 'getFeature') else None
                    if not f1 or not f1.isValid():
                        f1, _ = self.get_feature_by_fid(layer, fid1, err_geom)
                    if not f1 or not f1.isValid():
                        continue
                    parts_map[fid1] = self.extract_all_polyline_parts(f1.geometry())

                if fid2 not in parts_map:
                    f2 = layer.getFeature(int(fid2)) if hasattr(layer, 'getFeature') else None
                    if not f2 or not f2.isValid():
                        f2, _ = self.get_feature_by_fid(layer, fid2, err_geom)
                    if not f2 or not f2.isValid():
                        continue
                    parts_map[fid2] = self.extract_all_polyline_parts(f2.geometry())

                parts1 = parts_map[fid1]
                parts2 = parts_map[fid2]

                if not parts1 or not parts2:
                    continue

                merged_parts = self.merge_polyline_parts(parts1 + parts2)
                parts_map[fid1] = merged_parts

                g_clean = self.rebuild_line_geometry(layer, merged_parts)
                if 'f1' in locals() and 'f2' in locals() and f1 and f2 and f1.isValid() and f2.isValid():
                    self.merge_feature_attributes_on_dissolve(layer, fid1, f1, f2)
                layer.changeGeometry(int(fid1), g_clean)

                self.safe_delete_feature(layer, fid2)
                deleted_fids.add(fid2)
                fid_map[fid2] = fid1

                self.mark_as_fixed_batch(err, '🔗 Dissolve Pseudo-Node')
                fixed_count += 1

            except Exception as e:
                print(f"Error in batch_fix_pseudo_nodes: {e}")

        c = layer.commitChanges()
        if c:
            layer.triggerRepaint()

        if refresh_ui:
            self.clear_all_rubber_bands()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()

        if show_confirm:
            if c:
                QMessageBox.information(None, "Success", f"⚡ Batch Unification Complete! Dissolved {fixed_count} pseudo-node(s) in a single transaction.")
            else:
                QMessageBox.critical(None, "Error", "Could not save pseudo-node batch changes in QGIS.")

        return fixed_count
    def batch_fix_collinear_vertices(self, target_errors=None, show_confirm=True, refresh_ui=True):
        if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
            QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
            return 0

        if target_errors is None or isinstance(target_errors, bool):
            target_errors, is_selected_only = self.get_target_errors_for_batch('redundant_vertices')
        else:
            is_selected_only = True

        if not target_errors:
            if show_confirm:
                QMessageBox.information(None, "Info", "No pending redundant vertex issues found matching current selection.")
            return 0

        if show_confirm:
            if is_selected_only:
                title = "Confirm Clean Vertices (Selected Items)"
                msg = f"Do you want to clean redundant collinear vertices in the {len(target_errors)} SELECTED feature(s)?"
            else:
                title = "Confirm Clean Vertices (All Pending)"
                msg = f"No selection active. Do you want to clean redundant collinear vertices in ALL {len(target_errors)} pending feature(s) in the layer?"

            reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return 0

        layer = self.current_layer_a
        is_line = self.is_line_layer(layer)
        crs = layer.crs() if hasattr(layer, 'crs') else None
        is_geo = crs and hasattr(crs, 'isGeographic') and crs.isGeographic()
        eps_simp = 1e-7 if is_geo else 0.001

        node_to_fids = {}
        if is_line:
            for f_n in layer.getFeatures():
                rg = f_n.geometry()
                if rg and not rg.isEmpty():
                    g2d_n = self.make_2d_line_geom(rg)
                    if g2d_n and not g2d_n.isEmpty():
                        for v_n in g2d_n.vertices():
                            k_n = (round(v_n.x(), 4), round(v_n.y(), 4))
                            if k_n not in node_to_fids:
                                node_to_fids[k_n] = set()
                            node_to_fids[k_n].add(f_n.id())

        if not layer.isEditable():
            layer.startEditing()

        fixed_count = 0
        for err in target_errors:
            try:
                self.save_error_backup(err)
                layer_in = err.get('layer_a', layer)
                fid_in = err.get('f1_id')
                err_geom = err.get('geom')
                feat, err_lyr = self.get_feature_by_fid(layer_in, fid_in, err_geom)
                if not feat or not feat.isValid() or not is_valid_qgis_obj(err_lyr):
                    continue

                fid = feat.id()
                if err_lyr != layer and not err_lyr.isEditable():
                    err_lyr.startEditing()

                err_is_line = self.is_line_layer(err_lyr)
                if err_is_line:
                    g2d = self.make_2d_line_geom(feat.geometry())
                    clean_g = self.clean_and_purify_line_senior(g2d, fid, node_to_fids, eps=eps_simp)
                else:
                    clean_g = self.clean_and_purify_polygon_vertices(feat.geometry(), err_lyr)

                if clean_g and not clean_g.isEmpty() and clean_g.isGeosValid():
                    err_lyr.changeGeometry(fid, clean_g)
                    if err_lyr != layer:
                        err_lyr.commitChanges()
                        err_lyr.triggerRepaint()
                    self.mark_as_fixed_batch(err, '⚡ Batch Clean Vertices')
                    fixed_count += 1
            except Exception as e:
                print(f"Error in batch_fix_collinear_vertices: {e}")

        c = layer.commitChanges()
        if c:
            layer.triggerRepaint()

        if refresh_ui:
            self.clear_all_rubber_bands()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()

        if show_confirm:
            if c:
                QMessageBox.information(None, "Success", f"Redundant vertices purified in batch across {fixed_count} features!")
            else:
                QMessageBox.critical(None, "Error", "Could not save vertex cleaning changes in QGIS.")

        return fixed_count


    
    def set_select_errors_mode(self, mode):
        self.current_select_mode = mode
        if mode == 'polygon':
            self.btn_select_errors_tool.setText("🔺 Select Errors (Polygon)")
        else:
            self.btn_select_errors_tool.setText("🟩 Select Errors (Rectangle)")
        if self.btn_select_errors_tool.isChecked():
            self.activate_current_select_tool()

    def toggle_select_errors_tool(self, checked):
        if checked:
            self.activate_current_select_tool()
        else:
            self.deactivate_current_select_tool()

    def activate_current_select_tool(self):
        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if not canvas:
            return
        if getattr(self, 'current_select_mode', 'rectangle') == 'polygon':
            if not hasattr(self, 'polygon_picker_tool') or not self.polygon_picker_tool:
                self.polygon_picker_tool = ErrorPolygonPickerMapTool(canvas, self.select_errors_in_shape)
            canvas.setMapTool(self.polygon_picker_tool)
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("🔺 Polygon Select Active: Left-click points on map to draw polygon, Right-click to finish.")
        else:
            if not hasattr(self, 'rect_picker_tool') or not self.rect_picker_tool:
                self.rect_picker_tool = ErrorRectanglePickerMapTool(canvas, self.select_errors_in_shape)
            canvas.setMapTool(self.rect_picker_tool)
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("🟩 Rectangle Select Active: Left-click and drag on map canvas to draw selection box.")
        self.btn_select_errors_tool.setChecked(True)

    def deactivate_current_select_tool(self):
        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if canvas and hasattr(canvas, 'unsetMapTool'):
            if hasattr(self, 'rect_picker_tool') and self.rect_picker_tool:
                canvas.unsetMapTool(self.rect_picker_tool)
            if hasattr(self, 'polygon_picker_tool') and self.polygon_picker_tool:
                canvas.unsetMapTool(self.polygon_picker_tool)
        if hasattr(self, 'lbl_status') and self.lbl_status:
            self.lbl_status.setText("Selection tool deactivated.")
        if hasattr(self, 'btn_select_errors_tool') and self.btn_select_errors_tool:
            self.btn_select_errors_tool.setChecked(False)

    def select_errors_in_shape(self, shape_geom):
        if not hasattr(self, 'filtered_errors') or not self.filtered_errors or not shape_geom or shape_geom.isEmpty():
            return

        ref_layer = getattr(self, 'current_layer_a', None)
        target_geom = shape_geom

        canvas = self.iface.mapCanvas() if (self.iface and hasattr(self.iface, 'mapCanvas')) else None
        if canvas and is_valid_qgis_obj(ref_layer) and hasattr(ref_layer, 'crs'):
            canvas_crs = canvas.mapSettings().destinationCrs()
            layer_crs = ref_layer.crs()
            if canvas_crs and layer_crs and canvas_crs != layer_crs and canvas_crs.isValid() and layer_crs.isValid():
                try:
                    xform = QgsCoordinateTransform(canvas_crs, layer_crs, QgsProject.instance())
                    t_geom = QgsGeometry(shape_geom)
                    t_geom.transform(xform)
                    if t_geom and not t_geom.isEmpty():
                        target_geom = t_geom
                except Exception as _exc:
                    _ignore_exc(_exc)

        matching_rows = []
        for idx, err in enumerate(self.filtered_errors):
            if not err or self.is_error_fixed(err):
                continue
            err_g = err.get('geom')
            if not err_g or err_g.isEmpty():
                continue

            if target_geom.intersects(err_g):
                matching_rows.append(idx)

        if matching_rows:
            self.select_table_rows(matching_rows)
            self.table.blockSignals(False)

            self.on_select_error()
            if hasattr(self, 'lbl_status') and self.lbl_status:
                mode_str = "Polygon" if getattr(self, 'current_select_mode', 'rectangle') == 'polygon' else "Rectangle"
                self.lbl_status.setText(f"🔍 Selected {len(matching_rows)} topological error(s) inside {mode_str} area.")
        else:
            if hasattr(self, 'lbl_status') and self.lbl_status:
                self.lbl_status.setText("⚠️ No topological errors found inside the drawn shape.")

    def table_select_all(self):
        if hasattr(self, 'table') and self.table:
            all_rows = list(range(self.table.rowCount()))
            self.select_table_rows(all_rows)
            self.on_select_error()

    def table_deselect_all(self):
        if hasattr(self, 'table') and self.table:
            self.table.blockSignals(True)
            self.table.clearSelection()
            self.table.blockSignals(False)
            self.clear_all_rubber_bands()
            self.update_map_highlights()

    def table_invert_selection(self):
        if hasattr(self, 'table') and self.table:
            selected_rows = set(item.row() for item in self.table.selectedItems())
            inverted_rows = [r for r in range(self.table.rowCount()) if r not in selected_rows]
            self.select_table_rows(inverted_rows)
            self.selected_err_ids = set()
            for r in inverted_rows:
                if 0 <= r < len(self.filtered_errors):
                    e = self.filtered_errors[r]
                    if e and e.get('id'):
                        self.selected_err_ids.add(e['id'])
            self.on_select_error()
            self.update_map_highlights()

    def batch_fix_dangle_exception(self):
        if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
            QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
            return

        target_errors, is_selected_only = self.get_target_errors_for_batch('dangle')
        if not target_errors:
            QMessageBox.information(None, "Info", "No pending dangle issues found matching current selection.")
            return

        if is_selected_only:
            title = "Confirm Dangle Exception (Selected Items)"
            msg = f"Do you want to mark the {len(target_errors)} SELECTED dangle issue(s) as allowed exceptions?"
        else:
            title = "Confirm Dangle Exception (All Pending)"
            msg = f"No selection active. Do you want to mark ALL {len(target_errors)} pending dangle issue(s) in the layer as allowed exceptions?"

        reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            for err in target_errors:
                self.mark_as_exception(err, show_popup=False, refresh_ui=False)
            self.clear_all_rubber_bands()
            self.apply_error_filter()
            if self.iface and self.iface.mapCanvas():
                self.iface.mapCanvas().refresh()
            QMessageBox.information(None, "Success", f"Successfully marked {len(target_errors)} dangle(s) as allowed exceptions!")


    def batch_fix_multipart(self, target_errors=None, show_confirm=True, refresh_ui=True):
        try:
            if not self.current_layer_a or not is_valid_qgis_obj(self.current_layer_a):
                QMessageBox.warning(None, "Warning", "Please select a valid vector layer before running batch fix.")
                return 0

            if target_errors is None or isinstance(target_errors, bool):
                target_errors, is_selected_only = self.get_target_errors_for_batch('multipart')
            else:
                is_selected_only = True

            if not target_errors:
                if show_confirm:
                    QMessageBox.information(None, "Info", "No pending multi-part issues found matching current selection.")
                return 0

            if show_confirm:
                if is_selected_only:
                    title = "Confirm Split Multi-Part (Selected Items)"
                    msg = f"Do you want to split the {len(target_errors)} SELECTED multi-part feature(s) into single-part features?"
                else:
                    title = "Confirm Split Multi-Part (All Pending)"
                    msg = f"No selection active. Do you want to split ALL {len(target_errors)} pending multi-part feature(s) into single-part features?"

                reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes:
                    return 0

            layer = self.current_layer_a
            if not layer.isEditable():
                layer.startEditing()

            pk_idxs = set()
            try:
                if hasattr(layer, 'dataProvider') and layer.dataProvider():
                    pk_idxs = set(layer.dataProvider().pkAttributeIndexes())
            except Exception as _exc:
                _ignore_exc(_exc)

            fixed_count = 0
            split_parts_total = 0

            # Group errors by (layer_id, fid) so multiple selected parts of the same feature are processed together cleanly
            grouped_errs = {}
            for err in target_errors:
                layer_in = err.get('layer_a', layer)
                lyr_key = layer_in.id() if (is_valid_qgis_obj(layer_in) and hasattr(layer_in, 'id')) else id(layer)
                fid_in = err.get('f1_id')
                g_key = (lyr_key, fid_in)
                if g_key not in grouped_errs:
                    grouped_errs[g_key] = []
                grouped_errs[g_key].append(err)

            for (_, fid_in), err_list in grouped_errs.items():
                try:
                    rep_err = err_list[0]
                    layer_in = rep_err.get('layer_a', layer)
                    err_geom = rep_err.get('geom')

                    feat, err_lyr = self.get_feature_by_fid(layer_in, fid_in, err_geom)
                    if not feat or not feat.isValid() or not is_valid_qgis_obj(err_lyr):
                        continue

                    if err_lyr != layer and not err_lyr.isEditable():
                        err_lyr.startEditing()

                    fid = feat.id()
                    g = feat.geometry()
                    parts = self.extract_singlepart_geometries(g)
                    if len(parts) <= 1:
                        continue

                    err_pk_idxs = pk_idxs
                    if err_lyr != layer:
                        try:
                            err_pk_idxs = set(err_lyr.dataProvider().pkAttributeIndexes()) if (hasattr(err_lyr, 'dataProvider') and err_lyr.dataProvider()) else set()
                        except Exception:
                            err_pk_idxs = set()

                    orig_attrs = list(feat.attributes())

                    is_pt_err_lyr = self.is_point_layer(err_lyr)
                    pt_err_lyr_multi = is_pt_err_lyr and hasattr(err_lyr, 'wkbType') and QgsWkbTypes.isMultiType(err_lyr.wkbType())

                    def _prep_pt_b(geom_in):
                        g_out = QgsGeometry(geom_in)
                        if pt_err_lyr_multi and g_out and not g_out.isEmpty() and not g_out.isMultipart():
                            g_out.convertToMultiType()
                        return g_out

                    # Determine whether errors target specific parts or the entire feature
                    part_specific = any(('part_idx' in e or (e.get('geom') and not e.get('geom').isEmpty() and not e.get('geom').equals(g))) for e in err_list)

                    if part_specific:
                        matched_indices = set()
                        for e in err_list:
                            self.save_error_backup(e)
                            m_idx = self.find_matching_multipart_index(parts, e.get('geom'), e.get('part_idx'))
                            if m_idx >= 0:
                                matched_indices.add(m_idx)

                        if not matched_indices:
                            continue

                        if len(matched_indices) >= len(parts):
                            # All parts selected -> split everything cleanly
                            g0 = _prep_pt_b(parts[0]) if is_pt_err_lyr else parts[0]
                            err_lyr.changeGeometry(fid, g0)
                            for p in parts[1:]:
                                new_f = QgsFeature(err_lyr.fields())
                                attrs = list(orig_attrs)
                                for pk_i in err_pk_idxs:
                                    if 0 <= pk_i < len(attrs):
                                        attrs[pk_i] = None
                                new_f.setAttributes(attrs)
                                gp = _prep_pt_b(p) if is_pt_err_lyr else p
                                new_f.setGeometry(gp)
                                err_lyr.addFeature(new_f)
                            split_parts_total += len(parts)
                        else:
                            # Isolate only the selected parts into new singlepart features; keep remaining parts on original feature
                            remaining = [p for i, p in enumerate(parts) if i not in matched_indices]
                            isolated = [parts[i] for i in sorted(matched_indices)]
                            rem_geom = self.combine_remaining_singleparts(err_lyr, remaining)
                            if is_pt_err_lyr:
                                rem_geom = _prep_pt_b(rem_geom)
                            err_lyr.changeGeometry(fid, rem_geom)
                            for p in isolated:
                                new_f = QgsFeature(err_lyr.fields())
                                attrs = list(orig_attrs)
                                for pk_i in err_pk_idxs:
                                    if 0 <= pk_i < len(attrs):
                                        attrs[pk_i] = None
                                new_f.setAttributes(attrs)
                                gp = _prep_pt_b(p) if is_pt_err_lyr else p
                                new_f.setGeometry(gp)
                                err_lyr.addFeature(new_f)
                            if is_pt_err_lyr and len(remaining) == 1:
                                for e_sib in getattr(self, 'all_errors', []):
                                    if e_sib not in err_list and e_sib.get('layer_a') == err_lyr and e_sib.get('f1_id') == fid and self.get_normalized_category(e_sib) == 'multipart':
                                        self.mark_as_fixed_batch(e_sib, '🧩 Split into Singlepart')
                            split_parts_total += len(isolated)
                    else:
                        self.save_error_backup(rep_err)
                        g0 = _prep_pt_b(parts[0]) if is_pt_err_lyr else parts[0]
                        err_lyr.changeGeometry(fid, g0)
                        for p in parts[1:]:
                            new_f = QgsFeature(err_lyr.fields())
                            attrs = list(orig_attrs)
                            for pk_i in err_pk_idxs:
                                if 0 <= pk_i < len(attrs):
                                    attrs[pk_i] = None
                            new_f.setAttributes(attrs)
                            gp = _prep_pt_b(p) if is_pt_err_lyr else p
                            new_f.setGeometry(gp)
                            err_lyr.addFeature(new_f)
                        split_parts_total += len(parts)

                    if err_lyr != layer:
                        err_lyr.commitChanges()
                        err_lyr.triggerRepaint()

                    for e in err_list:
                        self.mark_as_fixed_batch(e, '🧩 Split into Singlepart')
                        fixed_count += 1
                except Exception as ex:
                    print(f"Batch multipart split error: {ex}")

            c = layer.commitChanges()
            if c:
                layer.triggerRepaint()

            if refresh_ui:
                self.clear_all_rubber_bands()
                self.apply_error_filter()
                if self.iface and self.iface.mapCanvas():
                    self.iface.mapCanvas().refresh()

            if show_confirm:
                if c:
                    QMessageBox.information(None, "Success", f"🧩 Batch Split Multi-Part Complete! Split {fixed_count} feature(s) into {split_parts_total} single-part features in a single transaction.")
                else:
                    QMessageBox.critical(None, "Error", "Could not save multi-part split changes in QGIS.")

            return fixed_count
        except Exception as e:
            if show_confirm:
                QMessageBox.critical(None, "Error", f"Failed to execute batch multi-part split: {e}")
            return 0

    def batch_fix_line_crossings(self, target_errors=None, show_confirm=True, refresh_ui=True):
        try:
            if not self.current_layer_a or not self.current_layer_a.isValid():
                QMessageBox.warning(None, "Warning", "Please select a valid primary vector layer.")
                return 0

            if not self.is_line_layer(self.current_layer_a):
                QMessageBox.warning(None, "Warning", "This batch function is exclusive to line layers.")
                return 0

            if target_errors is None or isinstance(target_errors, bool):
                target_errors, is_selected_only = self.get_target_errors_for_batch('line_crossing')
            else:
                is_selected_only = True

            if not target_errors:
                if show_confirm:
                    QMessageBox.information(None, "Info", "No pending line crossing issues found matching current selection.")
                return 0

            if show_confirm:
                if is_selected_only:
                    title = "Confirm Crossing Nodes (Selected Items)"
                    msg = f"Do you want to insert shared intersection nodes into the {len(target_errors)} SELECTED line crossing issue(s)?"
                else:
                    title = "Confirm Crossing Nodes (All Pending)"
                    msg = f"No selection active. Do you want to insert shared intersection nodes into ALL {len(target_errors)} pending line crossing issue(s) in the layer?"

                reply = QMessageBox.question(None, title, msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes:
                    return 0

            layers_edited = set()
            for err in target_errors:
                la = err.get('layer_a', self.current_layer_a)
                lb = err.get('layer_b', la)
                for lyr in (la, lb):
                    if is_valid_qgis_obj(lyr):
                        if not lyr.isEditable():
                            lyr.startEditing()
                        layers_edited.add(lyr)

            fixed_count = 0
            for err in target_errors:
                try:
                    if self.fix_line_intersection_insert_node(err, show_popup=False, refresh_ui=False, start_edit=False, commit_edit=False):
                        fixed_count += 1
                except Exception as ex:
                    print(f"Batch crossing node error: {ex}")

            for lyr in layers_edited:
                if is_valid_qgis_obj(lyr) and lyr.isEditable():
                    if lyr.commitChanges():
                        lyr.triggerRepaint()

            if refresh_ui:
                self.clear_all_rubber_bands()
                self.apply_error_filter()
                if self.iface and self.iface.mapCanvas():
                    self.iface.mapCanvas().refresh()

            if show_confirm:
                QMessageBox.information(None, "Success", f"⚡ Batch Crossing Node Creation Complete! Inserted shared intersection nodes for {fixed_count} line crossing issue(s) in a single transaction.")
            return fixed_count
        except Exception as e:
            QMessageBox.critical(None, "Error", f"Failed to execute batch crossing node creation: {e}")
            return 0


# Executa o painel no QGIS apenas quando o ficheiro for corrido diretamente como script na Consola

    