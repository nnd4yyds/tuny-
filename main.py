import re
import sys
import time
from collections import deque

import pyqtgraph as pg
import serial
import serial.tools.list_ports
from PySide6.QtCore import QSettings, QSignalBlocker, QThread, QTimer, Signal, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class SerialReaderThread(QThread):
    data_received = Signal(bytes)
    status_changed = Signal(str)

    def __init__(self, ser: serial.Serial):
        super().__init__()
        self.ser = ser
        self._running = True

    def run(self):
        self.status_changed.emit("接收线程已启动")
        while self._running:
            try:
                if self.ser and self.ser.is_open:
                    waiting = self.ser.in_waiting
                    if waiting > 0:
                        data = self.ser.read(waiting)
                        if data:
                            self.data_received.emit(data)
                    else:
                        self.msleep(20)
                else:
                    self.msleep(50)
            except serial.SerialException as e:
                self.status_changed.emit(f"串口异常: {e}")
                break
            except Exception as e:
                self.status_changed.emit(f"接收异常: {e}")
                break
        self.status_changed.emit("接收线程已退出")

    def stop(self):
        self._running = False
        self.wait(1000)


class SerialAssistant(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("tuny串口助手")
        self.resize(980, 620)

        self.ser = None
        self.reader_thread = None
        self.rx_count = 0
        self.tx_count = 0

        # 曲线数据
        self.max_points = 500
        self.plot_data = deque(maxlen=self.max_points)
        self.plot_index = deque(maxlen=self.max_points)
        self.sample_index = 0

        self.settings = QSettings("tuny", "serial_assistant")
        self.auto_send_timer = QTimer(self)
        self.auto_send_timer.timeout.connect(self.send_data)

        self.batch_send_timer = QTimer(self)
        self.batch_send_timer.setSingleShot(True)
        self.batch_send_timer.timeout.connect(self._send_next_batch_command)
        self.batch_send_active = False
        self.batch_send_index = 0

        self._build_ui()
        self.refresh_ports()
        self.load_settings()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # 顶部：串口配置
        cfg_group = QGroupBox("串口配置")
        cfg_layout = QGridLayout(cfg_group)

        self.port_combo = QComboBox()
        self.baud_combo = QComboBox()
        self.baud_combo.addItems(
            ["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200", "230400"]
        )
        self.baud_combo.setCurrentText("115200")

        self.data_bits_combo = QComboBox()
        self.data_bits_combo.addItems(["5", "6", "7", "8"])
        self.data_bits_combo.setCurrentText("8")

        self.stop_bits_combo = QComboBox()
        self.stop_bits_combo.addItems(["1", "1.5", "2"])
        self.stop_bits_combo.setCurrentText("1")

        self.parity_combo = QComboBox()
        self.parity_combo.addItems(["None", "Odd", "Even", "Mark", "Space"])
        self.parity_combo.setCurrentText("None")

        self.encoding_combo = QComboBox()
        self.encoding_combo.addItem("UTF-8", "utf-8")
        self.encoding_combo.addItem("GBK(简体中文)", "gbk")
        self.encoding_combo.addItem("GB2312", "gb2312")
        self.encoding_combo.addItem("GB18030", "gb18030")
        self.encoding_combo.addItem("BIG5(繁体中文)", "big5")
        self.encoding_combo.setCurrentIndex(0)

        self.refresh_btn = QPushButton("刷新端口")
        self.open_btn = QPushButton("打开串口")
        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.open_btn.clicked.connect(self.toggle_port)

        cfg_layout.addWidget(QLabel("端口"), 0, 0)
        cfg_layout.addWidget(self.port_combo, 0, 1)
        cfg_layout.addWidget(QLabel("波特率"), 0, 2)
        cfg_layout.addWidget(self.baud_combo, 0, 3)
        cfg_layout.addWidget(QLabel("数据位"), 0, 4)
        cfg_layout.addWidget(self.data_bits_combo, 0, 5)
        cfg_layout.addWidget(QLabel("停止位"), 0, 6)
        cfg_layout.addWidget(self.stop_bits_combo, 0, 7)
        cfg_layout.addWidget(QLabel("校验位"), 0, 8)
        cfg_layout.addWidget(self.parity_combo, 0, 9)
        cfg_layout.addWidget(QLabel("文本编码"), 0, 10)
        cfg_layout.addWidget(self.encoding_combo, 0, 11)
        cfg_layout.addWidget(self.refresh_btn, 0, 12)
        cfg_layout.addWidget(self.open_btn, 0, 13)

        # 中间：接收 + 曲线
        mid_layout = QHBoxLayout()

        rx_group = QGroupBox("接收区")
        rx_layout = QVBoxLayout(rx_group)

        rx_opt_layout = QHBoxLayout()
        self.rx_hex_check = QCheckBox("HEX显示")
        self.rx_time_check = QCheckBox("时间戳")
        self.rx_time_check.setChecked(True)
        self.toggle_plot_btn = QPushButton("展开曲线")
        self.clear_btn = QPushButton("清空接收")
        self.save_btn = QPushButton("保存日志")
        self.clear_btn.clicked.connect(self.clear_receive)
        self.save_btn.clicked.connect(self.save_log)
        self.toggle_plot_btn.clicked.connect(self.toggle_plot_panel)

        rx_opt_layout.addWidget(self.rx_hex_check)
        rx_opt_layout.addWidget(self.rx_time_check)
        rx_opt_layout.addWidget(self.toggle_plot_btn)
        rx_opt_layout.addStretch(1)
        rx_opt_layout.addWidget(self.clear_btn)
        rx_opt_layout.addWidget(self.save_btn)

        self.rx_text = QPlainTextEdit()
        self.rx_text.setReadOnly(True)

        rx_layout.addLayout(rx_opt_layout)
        rx_layout.addWidget(self.rx_text)

        self.plot_group = QGroupBox("实时曲线（从接收内容中提取数字）")
        plot_layout = QVBoxLayout(self.plot_group)
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground("w")
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self.plot_widget.setLabel("left", "Value")
        self.plot_widget.setLabel("bottom", "Sample")
        self.curve = self.plot_widget.plot(pen=pg.mkPen(color=(0, 114, 189), width=2))
        plot_layout.addWidget(self.plot_widget)

        mid_layout.addWidget(rx_group, 3)
        mid_layout.addWidget(self.plot_group, 2)
        self.plot_group.hide()

        # 底部：发送区 + 状态
        tx_group = QGroupBox("发送区")
        tx_layout = QGridLayout(tx_group)

        self.tx_input = QPlainTextEdit()
        self.tx_input.setFixedHeight(90)
        self.tx_input.setPlaceholderText("输入要发送的数据。HEX模式示例：AA 01 0D 0A")

        self.tx_hex_check = QCheckBox("HEX发送")
        self.tx_newline_check = QCheckBox("追加换行(\\r\\n)")
        self.tx_newline_check.setChecked(False)

        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self.on_send_button_clicked)

        self.auto_send_check = QCheckBox("自动发送(ms)")
        self.auto_send_interval = QSpinBox()
        self.auto_send_interval.setRange(10, 60000)
        self.auto_send_interval.setValue(1000)
        self.auto_send_check.toggled.connect(self.toggle_auto_send)
        self.auto_send_ms_label = QLabel("ms")

        self.expand_cmd_btn = QPushButton("展开命令")
        self.expand_cmd_btn.clicked.connect(self.toggle_command_panel)

        self.cmd_group = QGroupBox("多条命令一键发送")
        cmd_layout = QVBoxLayout(self.cmd_group)

        cmd_opt_layout = QHBoxLayout()
        self.cmd_hex_check = QCheckBox("一键发送HEX")
        self.cmd_newline_check = QCheckBox("一键发送追加换行(\\r\\n)")
        self.cmd_newline_check.setChecked(False)
        self.cmd_add_btn = QPushButton("+新增行")
        self.cmd_del_btn = QPushButton("-删除选中")
        self.cmd_send_btn = QPushButton("开始循环发送")

        self.cmd_add_btn.clicked.connect(self.add_command_row)
        self.cmd_del_btn.clicked.connect(self.delete_selected_command_rows)
        self.cmd_send_btn.clicked.connect(self.toggle_batch_commands_send)

        cmd_opt_layout.addWidget(self.cmd_hex_check)
        cmd_opt_layout.addWidget(self.cmd_newline_check)
        cmd_opt_layout.addWidget(self.cmd_add_btn)
        cmd_opt_layout.addWidget(self.cmd_del_btn)
        cmd_opt_layout.addStretch(1)
        cmd_opt_layout.addWidget(self.cmd_send_btn)

        self.cmd_table = QTableWidget(0, 5)
        self.cmd_table.setHorizontalHeaderLabels(["启用", "命令", "注释", "延时(ms)", "单发"])
        self.cmd_table.verticalHeader().setVisible(False)
        self.cmd_table.setAlternatingRowColors(True)
        header = self.cmd_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)

        cmd_layout.addLayout(cmd_opt_layout)
        cmd_layout.addWidget(self.cmd_table)
        self.cmd_group.hide()

        # 默认示例行
        self.add_command_row()

        tx_layout.addWidget(self.tx_input, 0, 0, 1, 6)
        tx_layout.addWidget(self.tx_hex_check, 1, 0)
        tx_layout.addWidget(self.tx_newline_check, 1, 1)
        tx_layout.addWidget(self.auto_send_check, 1, 2)
        tx_layout.addWidget(self.auto_send_interval, 1, 3)
        tx_layout.addWidget(self.auto_send_ms_label, 1, 4)
        tx_layout.addWidget(self.send_btn, 1, 5)
        tx_layout.addWidget(self.expand_cmd_btn, 2, 0, 1, 6)
        tx_layout.addWidget(self.cmd_group, 3, 0, 1, 6)

        status_layout = QHBoxLayout()
        self.status_label = QLabel("未连接")
        self.count_label = QLabel("RX: 0   TX: 0")
        self.more_tools_label = QLabel(
            '<a href="https://tn4uglydog.bbroot.com/tool">更多工具</a>'
        )
        self.more_tools_label.setOpenExternalLinks(True)

        status_layout.addWidget(self.status_label)
        status_layout.addStretch(1)
        status_layout.addWidget(self.more_tools_label)
        status_layout.addWidget(self.count_label)

        main_layout.addWidget(cfg_group)
        main_layout.addLayout(mid_layout, 1)
        main_layout.addWidget(tx_group)
        main_layout.addLayout(status_layout)

    # ---------------- 串口配置 ----------------
    def refresh_ports(self):
        self.port_combo.clear()
        ports = serial.tools.list_ports.comports()
        for p in ports:
            self.port_combo.addItem(f"{p.device} - {p.description}", p.device)
        if self.port_combo.count() == 0:
            self.port_combo.addItem("无可用串口", "")

    def _get_serial_config(self):
        # 数据位
        data_bits_map = {
            "5": serial.FIVEBITS,
            "6": serial.SIXBITS,
            "7": serial.SEVENBITS,
            "8": serial.EIGHTBITS,
        }
        # 停止位
        stop_bits_map = {
            "1": serial.STOPBITS_ONE,
            "1.5": serial.STOPBITS_ONE_POINT_FIVE,
            "2": serial.STOPBITS_TWO,
        }
        # 校验位
        parity_map = {
            "None": serial.PARITY_NONE,
            "Odd": serial.PARITY_ODD,
            "Even": serial.PARITY_EVEN,
            "Mark": serial.PARITY_MARK,
            "Space": serial.PARITY_SPACE,
        }

        port = self.port_combo.currentData()
        baud = int(self.baud_combo.currentText())
        data_bits = data_bits_map[self.data_bits_combo.currentText()]
        stop_bits = stop_bits_map[self.stop_bits_combo.currentText()]
        parity = parity_map[self.parity_combo.currentText()]

        return port, baud, data_bits, stop_bits, parity

    def toggle_port(self):
        if self.ser and self.ser.is_open:
            self.close_port()
        else:
            self.open_port()

    def _set_port_combo_by_data(self, port: str):
        if not port:
            return
        for i in range(self.port_combo.count()):
            if self.port_combo.itemData(i) == port:
                self.port_combo.setCurrentIndex(i)
                return

    def save_settings(self):
        self.settings.setValue("serial/port", self.port_combo.currentData() or "")
        self.settings.setValue("serial/baud", self.baud_combo.currentText())
        self.settings.setValue("serial/data_bits", self.data_bits_combo.currentText())
        self.settings.setValue("serial/stop_bits", self.stop_bits_combo.currentText())
        self.settings.setValue("serial/parity", self.parity_combo.currentText())
        self.settings.setValue("serial/encoding", self.encoding_combo.currentText())

        self.settings.setValue("send/hex", self.tx_hex_check.isChecked())
        self.settings.setValue("send/newline", self.tx_newline_check.isChecked())
        self.settings.setValue("send/auto_enabled", self.auto_send_check.isChecked())
        self.settings.setValue("send/auto_interval", self.auto_send_interval.value())

        self.settings.setValue("cmd/hex", self.cmd_hex_check.isChecked())
        self.settings.setValue("cmd/newline", self.cmd_newline_check.isChecked())

        self.settings.beginWriteArray("commands")
        for row in range(self.cmd_table.rowCount()):
            self.settings.setArrayIndex(row)
            enabled_item = self.cmd_table.item(row, 0)
            cmd_item = self.cmd_table.item(row, 1)
            comment_item = self.cmd_table.item(row, 2)
            delay_item = self.cmd_table.item(row, 3)

            self.settings.setValue(
                "enabled", bool(enabled_item and enabled_item.checkState() == Qt.Checked)
            )
            self.settings.setValue("command", cmd_item.text() if cmd_item else "")
            self.settings.setValue("comment", comment_item.text() if comment_item else "")
            self.settings.setValue("delay", delay_item.text() if delay_item else "1000")
        self.settings.endArray()
        self.settings.sync()

    def load_settings(self):
        self._set_port_combo_by_data(self.settings.value("serial/port", "", type=str))

        baud = self.settings.value("serial/baud", "115200", type=str)
        if self.baud_combo.findText(baud) >= 0:
            self.baud_combo.setCurrentText(baud)

        data_bits = self.settings.value("serial/data_bits", "8", type=str)
        if self.data_bits_combo.findText(data_bits) >= 0:
            self.data_bits_combo.setCurrentText(data_bits)

        stop_bits = self.settings.value("serial/stop_bits", "1", type=str)
        if self.stop_bits_combo.findText(stop_bits) >= 0:
            self.stop_bits_combo.setCurrentText(stop_bits)

        parity = self.settings.value("serial/parity", "None", type=str)
        if self.parity_combo.findText(parity) >= 0:
            self.parity_combo.setCurrentText(parity)

        encoding = self.settings.value("serial/encoding", "UTF-8", type=str)
        if self.encoding_combo.findText(encoding) >= 0:
            self.encoding_combo.setCurrentText(encoding)

        self.tx_hex_check.setChecked(self.settings.value("send/hex", False, type=bool))
        self.tx_newline_check.setChecked(self.settings.value("send/newline", False, type=bool))
        self.auto_send_interval.setValue(self.settings.value("send/auto_interval", 1000, type=int))
        with QSignalBlocker(self.auto_send_check):
            self.auto_send_check.setChecked(
                self.settings.value("send/auto_enabled", False, type=bool)
            )

        self.cmd_hex_check.setChecked(self.settings.value("cmd/hex", False, type=bool))
        self.cmd_newline_check.setChecked(self.settings.value("cmd/newline", False, type=bool))

        size = self.settings.beginReadArray("commands")
        if size > 0:
            self.cmd_table.setRowCount(0)
            for i in range(size):
                self.settings.setArrayIndex(i)
                self.add_command_row()
                row = self.cmd_table.rowCount() - 1

                enabled = self.settings.value("enabled", True, type=bool)
                command = self.settings.value("command", "", type=str)
                comment = self.settings.value("comment", "", type=str)
                delay = self.settings.value("delay", "1000", type=str)

                enabled_item = self.cmd_table.item(row, 0)
                if enabled_item:
                    enabled_item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)

                cmd_item = self.cmd_table.item(row, 1)
                if cmd_item:
                    cmd_item.setText(command)

                comment_item = self.cmd_table.item(row, 2)
                if comment_item:
                    comment_item.setText(comment)

                delay_item = self.cmd_table.item(row, 3)
                if delay_item:
                    delay_item.setText(delay)
        self.settings.endArray()

    def open_port(self):
        port, baud, data_bits, stop_bits, parity = self._get_serial_config()
        if not port:
            QMessageBox.warning(self, "提示", "请选择有效串口")
            return
        try:
            self.ser = serial.Serial(
                port=port,
                baudrate=baud,
                bytesize=data_bits,
                stopbits=stop_bits,
                parity=parity,
                timeout=0,
            )
            self.reader_thread = SerialReaderThread(self.ser)
            self.reader_thread.data_received.connect(self.on_data_received)
            self.reader_thread.status_changed.connect(self.append_status)
            self.reader_thread.start()

            self.open_btn.setText("关闭串口")
            self.status_label.setText(f"已连接: {port} @ {baud}")
            self.append_status(f"串口已打开: {port}, {baud}")

            if self.auto_send_check.isChecked():
                ms = self.auto_send_interval.value()
                self.auto_send_timer.start(ms)
                self.append_status(f"自动发送已恢复: {ms} ms")
        except Exception as e:
            QMessageBox.critical(self, "打开失败", str(e))
            self.append_status(f"打开串口失败: {e}")

    def close_port(self):
        try:
            self.stop_batch_commands_send()
            if self.reader_thread:
                self.reader_thread.stop()
                self.reader_thread = None
            if self.ser and self.ser.is_open:
                self.ser.close()
            self.append_status("串口已关闭")
        except Exception as e:
            self.append_status(f"关闭串口异常: {e}")
        finally:
            self.open_btn.setText("打开串口")
            self.status_label.setText("未连接")

    # ---------------- 收发处理 ----------------
    def _get_text_encoding(self) -> str:
        encoding = self.encoding_combo.currentData() or "utf-8"
        try:
            "".encode(encoding)
        except LookupError:
            encoding = "utf-8"
        return encoding

    def on_send_button_clicked(self):
        self.send_data(show_popup=True)

    def send_data(self, show_popup: bool = False):
        if not (self.ser and self.ser.is_open):
            self.append_status("发送失败：串口未打开")
            if show_popup:
                QMessageBox.warning(self, "提示", "串口未打开，请先打开串口")
            return

        text = self.tx_input.toPlainText().strip()
        if not text:
            return

        try:
            if self.tx_hex_check.isChecked():
                # 支持 "AA 01 0D 0A" / "AA010D0A"
                cleaned = text.replace(" ", "").replace("\n", "").replace("\r", "")
                if len(cleaned) % 2 != 0:
                    raise ValueError("HEX 字符串长度必须为偶数")
                payload = bytes.fromhex(cleaned)
            else:
                if self.tx_newline_check.isChecked():
                    text += "\r\n"
                payload = text.encode(self._get_text_encoding(), errors="replace")

            self.ser.write(payload)
            self.tx_count += len(payload)
            self.update_count()
            self.append_status(f"发送 {len(payload)} 字节")
        except Exception as e:
            self.append_status(f"发送失败: {e}")

    def on_data_received(self, data: bytes):
        self.rx_count += len(data)
        self.update_count()

        # 显示
        if self.rx_hex_check.isChecked():
            body = " ".join(f"{b:02X}" for b in data)
        else:
            body = data.decode(self._get_text_encoding(), errors="replace")

        if self.rx_time_check.isChecked():
            ts = time.strftime("%H:%M:%S")
            text = f"[{ts}] {body}"
        else:
            text = body

        self.rx_text.appendPlainText(text)

        # 提取数字并绘图
        decoded = data.decode(self._get_text_encoding(), errors="ignore")
        nums = re.findall(r"[-+]?\d*\.?\d+", decoded)
        for n in nums:
            try:
                val = float(n)
                self.sample_index += 1
                self.plot_index.append(self.sample_index)
                self.plot_data.append(val)
            except ValueError:
                pass
        if self.plot_data:
            self.curve.setData(list(self.plot_index), list(self.plot_data))

    def toggle_auto_send(self, enabled: bool):
        if enabled:
            ms = self.auto_send_interval.value()
            self.auto_send_timer.start(ms)
            self.append_status(f"自动发送已开启: {ms} ms")
        else:
            self.auto_send_timer.stop()
            self.append_status("自动发送已关闭")

    def toggle_plot_panel(self):
        visible = not self.plot_group.isVisible()
        self.plot_group.setVisible(visible)
        self.toggle_plot_btn.setText("收起曲线" if visible else "展开曲线")
        self.append_status("实时曲线已展开" if visible else "实时曲线已收起")

    def toggle_command_panel(self):
        visible = not self.cmd_group.isVisible()
        self.cmd_group.setVisible(visible)
        self.expand_cmd_btn.setText("收起命令" if visible else "展开命令")

        # 展开命令区时隐藏普通发送区，收起时恢复
        self.tx_input.setVisible(not visible)
        self.tx_hex_check.setVisible(not visible)
        self.tx_newline_check.setVisible(not visible)
        self.auto_send_check.setVisible(not visible)
        self.auto_send_interval.setVisible(not visible)
        self.auto_send_ms_label.setVisible(not visible)
        self.send_btn.setVisible(not visible)

        self.append_status("多命令发送区已展开" if visible else "多命令发送区已收起")

    def add_command_row(self):
        row = self.cmd_table.rowCount()
        self.cmd_table.insertRow(row)

        enabled_item = QTableWidgetItem("")
        enabled_item.setCheckState(Qt.Checked)
        self.cmd_table.setItem(row, 0, enabled_item)

        self.cmd_table.setItem(row, 1, QTableWidgetItem(""))
        self.cmd_table.setItem(row, 2, QTableWidgetItem(""))
        self.cmd_table.setItem(row, 3, QTableWidgetItem("1000"))

        send_btn = QPushButton("发送")
        send_btn.clicked.connect(self.send_single_command_from_button)
        self.cmd_table.setCellWidget(row, 4, send_btn)

    def delete_selected_command_rows(self):
        rows = sorted({idx.row() for idx in self.cmd_table.selectedIndexes()}, reverse=True)
        if not rows:
            self.append_status("未选中要删除的命令行")
            return

        for row in rows:
            self.cmd_table.removeRow(row)

        # 重新绑定单发按钮对应行号
        for row in range(self.cmd_table.rowCount()):
            btn = QPushButton("发送")
            btn.clicked.connect(self.send_single_command_from_button)
            self.cmd_table.setCellWidget(row, 4, btn)

        self.append_status(f"已删除 {len(rows)} 行命令")

    def _build_payload(self, line: str) -> bytes:
        if self.cmd_hex_check.isChecked():
            cleaned = line.replace(" ", "")
            if len(cleaned) % 2 != 0:
                raise ValueError("HEX 长度必须为偶数")
            return bytes.fromhex(cleaned)

        text = line
        if self.cmd_newline_check.isChecked():
            text += "\r\n"
        return text.encode(self._get_text_encoding(), errors="replace")

    def send_single_command_from_button(self):
        btn = self.sender()
        if btn is None:
            return

        row = -1
        for i in range(self.cmd_table.rowCount()):
            if self.cmd_table.cellWidget(i, 4) is btn:
                row = i
                break

        if row < 0:
            self.append_status("单发失败：未找到命令行")
            return

        self.send_single_command(row)

    def send_single_command(self, row: int):
        if row < 0 or row >= self.cmd_table.rowCount():
            return
        if not (self.ser and self.ser.is_open):
            self.append_status("单发失败：串口未打开")
            return

        cmd_item = self.cmd_table.item(row, 1)
        cmd = (cmd_item.text().strip() if cmd_item else "")
        if not cmd:
            self.append_status(f"第 {row + 1} 行命令为空")
            return

        try:
            payload = self._build_payload(cmd)
            self.ser.write(payload)
            self.tx_count += len(payload)
            self.update_count()
            self.append_status(f"第 {row + 1} 行已发送 {len(payload)} 字节")
        except Exception as e:
            self.append_status(f"第 {row + 1} 行发送失败: {e}")

    def _get_enabled_command_rows(self):
        rows = []
        for row in range(self.cmd_table.rowCount()):
            enabled_item = self.cmd_table.item(row, 0)
            cmd_item = self.cmd_table.item(row, 1)
            cmd = (cmd_item.text().strip() if cmd_item else "")
            if enabled_item and enabled_item.checkState() == Qt.Checked and cmd:
                rows.append(row)
        return rows

    def toggle_batch_commands_send(self):
        if self.batch_send_active:
            self.stop_batch_commands_send()
        else:
            self.start_batch_commands_send()

    def start_batch_commands_send(self):
        if not (self.ser and self.ser.is_open):
            self.append_status("循环发送启动失败：串口未打开")
            return

        rows_to_send = self._get_enabled_command_rows()
        if not rows_to_send:
            self.append_status("循环发送启动失败：没有勾选且有内容的命令")
            return

        self.batch_send_active = True
        self.batch_send_index = 0
        self.cmd_send_btn.setText("停止循环发送")
        self.append_status(f"循环发送已启动：共 {len(rows_to_send)} 条命令")
        self._send_next_batch_command()

    def stop_batch_commands_send(self):
        was_running = self.batch_send_active or self.batch_send_timer.isActive()
        self.batch_send_active = False
        self.batch_send_timer.stop()
        self.batch_send_index = 0
        self.cmd_send_btn.setText("开始循环发送")
        if was_running:
            self.append_status("循环发送已停止")

    def _send_next_batch_command(self):
        if not self.batch_send_active:
            return

        if not (self.ser and self.ser.is_open):
            self.append_status("循环发送已停止：串口未打开")
            self.stop_batch_commands_send()
            return

        rows_to_send = self._get_enabled_command_rows()
        if not rows_to_send:
            self.append_status("循环发送已停止：没有勾选且有内容的命令")
            self.stop_batch_commands_send()
            return

        if self.batch_send_index >= len(rows_to_send):
            self.batch_send_index = 0

        row = rows_to_send[self.batch_send_index]
        cmd_item = self.cmd_table.item(row, 1)
        delay_item = self.cmd_table.item(row, 3)
        cmd = (cmd_item.text().strip() if cmd_item else "")

        delay_ms = 0
        if delay_item and delay_item.text().strip():
            try:
                delay_ms = max(0, int(delay_item.text().strip()))
            except ValueError:
                self.append_status(f"第 {row + 1} 行延时无效，按 0ms 处理")
                delay_ms = 0

        try:
            payload = self._build_payload(cmd)
            self.ser.write(payload)
            self.tx_count += len(payload)
            self.update_count()
            self.append_status(f"循环发送：第 {row + 1} 行，{len(payload)} 字节")
        except Exception as e:
            self.append_status(f"循环发送第 {row + 1} 行失败: {e}")

        self.batch_send_index = (self.batch_send_index + 1) % len(rows_to_send)
        self.batch_send_timer.start(max(1, delay_ms))

    # ---------------- 辅助 ----------------
    def append_status(self, msg: str):
        self.status_label.setText(msg)

    def update_count(self):
        self.count_label.setText(f"RX: {self.rx_count}   TX: {self.tx_count}")

    def clear_receive(self):
        self.rx_text.clear()
        self.plot_data.clear()
        self.plot_index.clear()
        self.curve.clear()
        self.append_status("接收区已清空")

    def save_log(self):
        text = self.rx_text.toPlainText()
        if not text:
            self.append_status("无日志可保存")
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "保存日志", "serial_log.txt", "Text Files (*.txt);;All Files (*)"
        )
        if not file_path:
            return
        try:
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(text)
            self.append_status(f"日志已保存: {file_path}")
        except Exception as e:
            self.append_status(f"保存失败: {e}")

    def closeEvent(self, event):
        self.save_settings()
        self.auto_send_timer.stop()
        self.close_port()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    win = SerialAssistant()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
