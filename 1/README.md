# 树莓派健身动作指导程序

当前版本支持深蹲、俯卧撑、平板支撑的基础姿态判断、次数/有效时长统计和实时画面提示。姿态推理在本机运行，不上传摄像头画面。

## 树莓派部署

建议使用 Raspberry Pi OS 64-bit。官方 CSI 摄像头优先使用系统 Picamera2；USB 摄像头可使用 OpenCV。先在终端执行：

如果当前 apt 官方源下载慢，可先临时使用清华镜像更新 Debian/Raspberry Pi 软件包索引（适用于 Trixie；其他系统版本请按清华镜像帮助页选择对应代号）：

```bash
sudo sed -i 's|deb.debian.org/debian|mirrors.tuna.tsinghua.edu.cn/debian|g' /etc/apt/sources.list.d/debian.sources
sudo sed -i 's|archive.raspberrypi.com/debian|mirrors.tuna.tsinghua.edu.cn/raspberrypi|g' /etc/apt/sources.list.d/raspi.sources
sudo apt update
sudo apt install -y python3-picamera2 python3-opencv python3-numpy python3-venv espeak-ng
```

若文件名或原始源地址与上面不同，不要直接运行 `sed`；查看 `/etc/apt/sources.list.d/`，并按清华的 [Debian 镜像帮助](https://mirrors.tuna.tsinghua.edu.cn/help/debian/) 与 [Raspberry Pi 镜像帮助](https://mirrors.tuna.tsinghua.edu.cn/help/raspberrypi/) 将发行版代号（例如 `bookworm` 或 `trixie`）和仓库地址对应替换。安全更新源可继续保留官方地址，以便及时获取安全更新。

MediaPipe 在不同树莓派系统/Python 版本上的可用 wheel 不完全相同。先尝试系统 Python 安装：

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -i https://pypi.tuna.tsinghua.edu.cn/simple mediapipe Flask
```

pip 镜像可以加速下载，但不会解决 ARM wheel 不兼容问题。若安装失败，需要根据 Raspberry Pi OS、Python 版本和 CPU 架构选择兼容的 MediaPipe wheel；不要盲目升级系统 Python。Picamera2、OpenCV 和 NumPy 已优先通过 apt 安装，避免在树莓派上从源码编译。将 `main.py` 放到树莓派后运行：

```bash
python3 main.py --exercise squat
python3 main.py --exercise pushup
python3 main.py --exercise plank
```

摄像头建议固定在身体侧前方，保持完整身体和关节在画面内，光线充足。界面按 `1/2/3` 切换动作，按 `q` 退出。USB 摄像头不是编号 0 时可用 `--camera 1`。语音可用 `--voice` 开启；中文语音是否可用取决于系统安装的 espeak-ng 语音数据。

## Web 管理页与数据库

项目使用 Python 自带的 SQLite，无需另外安装或启动数据库服务。第一次启动动作程序或 Web 页面时会自动创建 `data/workout.sqlite3`，保存设置、实时运行状态和训练记录。训练结束后会记录动作、开始/结束时间、训练时长、动作次数；平板支撑会记录姿势合格秒数。

在树莓派终端进入本项目目录后，分别启动动作程序和管理页（建议各开一个终端）：

```bash
cd ~/Desktop/1
source ~/.venv311/bin/activate
python main.py
```

```bash
cd ~/Desktop/1
source ~/.venv311/bin/activate
python web_app.py
```

在树莓派桌面浏览器打开 `http://127.0.0.1:5000`。如果要从同一局域网内的电脑访问，在树莓派上这样启动：

```bash
python web_app.py --host 0.0.0.0
```

然后在电脑浏览器打开 `http://树莓派的IP地址:5000`。管理页可以查看运行状态、摄像头和姿态推理帧率、提示内容及最近 50 次训练，也可以保存默认动作、摄像头编号、画面尺寸、推理间隔、推理图像尺寸和语音开关，并导出完整训练记录 CSV。保存的设置在重新启动 `main.py` 后生效；命令行参数仍可临时覆盖默认配置。训练数据保存在 `data/workout.sqlite3`。若直接备份数据库文件，请先停止动作程序和 Web 页面，再复制文件；也可以在管理页导出 CSV。局域网访问没有登录验证，请只在可信网络中开放。

## 当前实现边界

- 提示画面由 OpenCV 窗口显示，HDMI 屏可直接使用。I2C/SPI LCD 需要知道屏幕型号后增加对应显示驱动；当前没有假定具体 LCD。
- 深蹲与俯卧撑次数用角度阈值和上下阶段状态机估算；平板统计姿势合格时长。阈值属于原型规则，应在实际机位、衣着和用户群体上调整。
- 任务书提出的 85% 准确率和小于 1 秒响应时延，需要在树莓派实机上采集代表性动作视频并测量后才能确认；代码当前不能证明已达到指标。
- 当前按双侧关键点均可见来计算，建议使用侧面机位；遮挡、镜像方向和摄像头畸变可能影响结果。

## 可调参数

默认画面为 640×480、MediaPipe `model_complexity=0`，适合先验证树莓派性能。可用 `--width`、`--height` 调整分辨率。更低分辨率通常更快，但关键点质量可能下降。
