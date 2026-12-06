# Topology Checker & Fixer (QGIS Plugin)

**Topology Checker & Fixer** is a native PyQGIS plugin for interactive topological auditing, visual map diagnostics, and automated single/group/batch geometry remediation across **Point**, **Line**, and **Polygon** vector layers.

## Features

- **Rule-Based Topology Auditing**: Configure per-layer and inter-layer topology rules saved directly in the QGIS project.
- **Interactive Map Diagnostics**: Color-coded map highlights (`QgsRubberBand`), error table filtering by configured rules, and polygon-based map selection tools.
- **Automated & Interactive Remediation**:
  - **Polygons**: Overlap subtraction/merge, internal gap filling/merging, OGC `makeValid()`, exact duplicate detection with side-by-side attribute comparison and row-by-row attribute transfer, per-part `MultiPolygon` splitting, collinear vertex purification, and inter-layer coverage/overlap checks.
  - **Lines**: Dangle extend/trim/snap and interactive continuation, pseudo-node dissolution, crossing intersection node insertion, OGC geometry repair, duplicate removal, per-part `MultiLineString` splitting, collinear vertex cleaning, and inter-layer checks.
  - **Points**: Duplicate/proximity checks, `Must be coincident with` (Snap to Layer B), `Must be properly inside polygon`, `Must be covered by line`, `Must be covered by endpoint of`, and per-part `MultiPoint` splitting.
- **Safe Editing & Reporting**: Undo/revert support for resolved errors, exception marking, and exportable **HTML** and **CSV** Topological Quality Control reports.

## Requirements

- QGIS 3.0+ and future versions (QGIS 3.x / 4.x+ compatible, Qt5/Qt6 ready; uses native PyQGIS with no external third-party dependencies).

## Installation

1. Download `qgis-topology-checker-fixer-v1.0-official-bundle.zip`.
2. In QGIS, open **Plugins -> Manage and Install Plugins... -> Install from ZIP**.
3. Select the ZIP file and click **Install Plugin**.
4. Access **Topology Checker & Fixer** from the **Vector** menu or toolbar.

## License

This plugin is free software distributed under the **GNU General Public License v2.0 or later** (`LICENSE`).
