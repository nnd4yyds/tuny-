# tuny 串口助手

基于 PySide6 + pyqtgraph 的串口调试工具。

## 功能

- 串口配置：端口、波特率、数据位、停止位、校验位、文本编码
- 收发数据：文本 / HEX 模式，支持时间戳显示
- 实时曲线：从接收数据中自动提取数字并绘图
- 自动发送：可设置定时自动发送
- 多条命令一键发送：支持启用/禁用、延时、循环发送、单发
- 日志保存：将接收区内容导出为文本文件
- 配置持久化：关闭时自动保存串口参数和命令列表

## 依赖

```bash
pip install PySide6 pyserial pyqtgraph
```

## 运行

```bash
python main.py
```

## 打包

```bash
pip install pyinstaller
pyinstaller serial_assistant.spec
```

## License

MIT