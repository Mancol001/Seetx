BG, PANEL, FIELD, BORDER = "#111418", "#1a1f25", "#0d1013", "#2c343d"
TEXT, DIM, ACCENT, RED, AMBER, GREEN = "#e3e8ee", "#8a95a3", "#3d8bd9", "#e5484d", "#ffb84d", "#46c46a"

STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 13px; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#card QWidget {{ background: {PANEL}; }}
QLabel#title {{ font-size: 24px; font-weight: bold; }}
QLabel#heading {{ font-size: 15px; font-weight: bold; }}
QLabel#hint {{ color: {DIM}; font-size: 12px; }}
QFrame#card QLineEdit, QFrame#card QPlainTextEdit, QFrame#card QComboBox,
QFrame#card QSpinBox, QFrame#card QDoubleSpinBox, QFrame#card QTableWidget {{
    background: {FIELD}; border: 1px solid {BORDER}; border-radius: 4px; padding: 4px 6px;
    selection-background-color: {ACCENT}; }}
QFrame#card QDoubleSpinBox#frequency {{ font-size: 22px; font-weight: bold; }}
QPushButton {{ background: #262c34; border: 1px solid #3c4550; border-radius: 4px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5a636e; border-color: {BORDER}; }}
QFrame#card QPushButton#tx {{ background: {ACCENT}; border: 0; color: white; font-size: 18px;
                             font-weight: bold; padding: 14px; }}
QFrame#card QPushButton#tx:checked {{ background: {RED}; }}
QFrame#card QPushButton#tx:disabled {{ background: #2a333d; color: #6b7580; }}
QToolButton#section {{ border: 0; padding: 6px; font-weight: bold; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 4px; }}
QFrame#card QProgressBar {{ background: {FIELD}; }}
QProgressBar::chunk {{ background: {GREEN}; }}
QHeaderView::section {{ background: {PANEL}; color: {DIM}; border: 0; padding: 4px; }}
"""
