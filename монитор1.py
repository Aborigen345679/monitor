#!/usr/bin/env python3
"""
Resource Monitor - Локальная система мониторинга ресурсов ПК
Упрощенная версия для Windows без модуля curses
"""

import os
import sys
import time
import json
import csv
import threading
import queue
import http.server
import socketserver
import urllib.parse
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any
import math
import platform
import subprocess
import shutil
import signal
import msvcrt  # Для Windows input

# ==================== КОНФИГУРАЦИЯ ====================

class Config:
    """Конфигурация приложения"""
    UPDATE_INTERVAL = 1.0  # секунды между обновлениями
    HISTORY_SIZE = 300  # количество точек истории для графиков
    DATA_DIR = Path("monitor_data")
    LOG_FILE = DATA_DIR / "metrics.log"
    CONFIG_FILE = DATA_DIR / "config.json"
    
    # Пороговые значения для оповещений
    ALERT_THRESHOLDS = {
        'cpu_percent': 90.0,
        'memory_percent': 85.0,
        'disk_percent': 90.0,
        'temperature': 80.0
    }
    
    @classmethod
    def ensure_data_dir(cls):
        """Создать директорию для данных, если её нет"""
        cls.DATA_DIR.mkdir(exist_ok=True)
    
    @classmethod
    def load_config(cls):
        """Загрузить конфигурацию из файла"""
        if cls.CONFIG_FILE.exists():
            try:
                with open(cls.CONFIG_FILE, 'r') as f:
                    data = json.load(f)
                    cls.ALERT_THRESHOLDS.update(data.get('thresholds', {}))
            except:
                pass
    
    @classmethod
    def save_config(cls):
        """Сохранить конфигурацию в файл"""
        config_data = {
            'thresholds': cls.ALERT_THRESHOLDS,
            'last_updated': datetime.now().isoformat()
        }
        with open(cls.CONFIG_FILE, 'w') as f:
            json.dump(config_data, f, indent=2)

# ==================== СБОР МЕТРИК ====================

class SystemMetrics:
    """Класс для сбора системных метрик с использованием psutil"""
    
    def __init__(self):
        # Попробовать импортировать psutil, если нет - использовать fallback
        try:
            import psutil
            self.psutil = psutil
            self.use_psutil = True
            print("✓ Используется psutil для сбора метрик")
        except ImportError:
            self.use_psutil = False
            print("⚠ psutil не установлен, используется упрощенный сбор метрик")
            print("  Установите: pip install psutil")
    
    def get_cpu_usage(self) -> float:
        """Получить использование CPU в процентах"""
        if self.use_psutil:
            return self.psutil.cpu_percent(interval=0.1)
        
        try:
            if platform.system() == "Windows":
                import ctypes
                kernel32 = ctypes.windll.kernel32
                
                class FILETIME(ctypes.Structure):
                    _fields_ = [
                        ("dwLowDateTime", ctypes.c_uint32),
                        ("dwHighDateTime", ctypes.c_uint32)
                    ]
                
                idle = FILETIME()
                kernel = FILETIME()
                user = FILETIME()
                
                if kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                    idle_time = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
                    kernel_time = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
                    user_time = (user.dwHighDateTime << 32) | user.dwLowDateTime
                    
                    total = kernel_time + user_time
                    if total > 0:
                        return ((total - idle_time) / total) * 100
        except:
            pass
        return 0.0
    
    def get_memory_info(self) -> Dict[str, Any]:
        """Получить информацию о памяти"""
        if self.use_psutil:
            mem = self.psutil.virtual_memory()
            return {
                'total': mem.total,
                'available': mem.available,
                'used': mem.used,
                'percent': mem.percent
            }
        
        try:
            if platform.system() == "Windows":
                import ctypes
                kernel32 = ctypes.windll.kernel32
                
                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)
                    ]
                
                memory_status = MEMORYSTATUSEX()
                memory_status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                
                if kernel32.GlobalMemoryStatusEx(ctypes.byref(memory_status)):
                    total = memory_status.ullTotalPhys
                    available = memory_status.ullAvailPhys
                    used = total - available
                    percent = (used / total) * 100 if total > 0 else 0
                    
                    return {
                        'total': total,
                        'available': available,
                        'used': used,
                        'percent': percent
                    }
        except:
            pass
        
        # Fallback значения
        return {
            'total': 16 * 1024**3,  # 16 GB
            'available': 8 * 1024**3,  # 8 GB
            'used': 8 * 1024**3,  # 8 GB
            'percent': 50.0
        }
    
    def get_disk_info(self) -> Dict[str, Any]:
        """Получить информацию о диске"""
        if self.use_psutil:
            disk = self.psutil.disk_usage('/')
            return {
                'total': disk.total,
                'free': disk.free,
                'used': disk.used,
                'percent': disk.percent
            }
        
        try:
            if platform.system() == "Windows":
                import ctypes
                import ctypes.wintypes
                
                total_bytes = ctypes.c_ulonglong(0)
                free_bytes = ctypes.c_ulonglong(0)
                
                ctypes.windll.kernel32.GetDiskFreeSpaceExW(
                    ctypes.c_wchar_p("C:\\"),
                    None,
                    ctypes.byref(total_bytes),
                    ctypes.byref(free_bytes)
                )
                
                total = total_bytes.value
                free = free_bytes.value
                used = total - free
                percent = (used / total) * 100 if total > 0 else 0
                
                return {
                    'total': total,
                    'free': free,
                    'used': used,
                    'percent': percent
                }
        except:
            pass
        
        # Fallback значения
        return {
            'total': 500 * 1024**3,  # 500 GB
            'free': 200 * 1024**3,  # 200 GB
            'used': 300 * 1024**3,  # 300 GB
            'percent': 60.0
        }
    
    def get_network_info(self) -> Dict[str, Any]:
        """Получить информацию о сети"""
        if self.use_psutil:
            net = self.psutil.net_io_counters()
            return {
                'bytes_sent': net.bytes_sent,
                'bytes_recv': net.bytes_recv,
                'packets_sent': net.packets_sent,
                'packets_recv': net.packets_recv
            }
        
        return {
            'bytes_sent': 0,
            'bytes_recv': 0,
            'packets_sent': 0,
            'packets_recv': 0
        }
    
    def get_temperature(self) -> Optional[float]:
        """Получить температуру CPU"""
        if self.use_psutil:
            try:
                temps = self.psutil.sensors_temperatures()
                if temps and 'coretemp' in temps:
                    return temps['coretemp'][0].current
                # Для Windows попробовать WMI
                if platform.system() == "Windows":
                    try:
                        import wmi
                        w = wmi.WMI(namespace="root\\wmi")
                        temperature_info = w.MSAcpi_ThermalZoneTemperature()[0]
                        return temperature_info.CurrentTemperature / 10.0 - 273.15
                    except:
                        pass
            except:
                pass
        return None
    
    def get_all_metrics(self) -> Dict[str, Any]:
        """Собрать все метрики"""
        timestamp = datetime.now()
        
        # CPU
        cpu_percent = self.get_cpu_usage()
        
        # Память
        memory = self.get_memory_info()
        
        # Диск
        disk = self.get_disk_info()
        
        # Температура
        temperature = self.get_temperature()
        
        # Сеть
        network = self.get_network_info()
        
        # Системная информация
        system_info = {
            'platform': platform.platform(),
            'processor': platform.processor(),
            'python_version': platform.python_version(),
            'hostname': platform.node(),
        }
        
        # Количество ядер CPU
        if self.use_psutil:
            system_info['cpu_cores'] = self.psutil.cpu_count(logical=True)
            system_info['cpu_cores_physical'] = self.psutil.cpu_count(logical=False)
        
        return {
            'timestamp': timestamp.isoformat(),
            'cpu_percent': cpu_percent,
            'memory': memory,
            'disk': disk,
            'temperature': temperature,
            'network': network,
            'system': system_info
        }

# ==================== ИСТОРИЯ МЕТРИК ====================

class MetricsHistory:
    """Класс для хранения истории метрик"""
    
    def __init__(self, max_size: int = Config.HISTORY_SIZE):
        self.max_size = max_size
        self.cpu_history = deque(maxlen=max_size)
        self.memory_history = deque(maxlen=max_size)
        self.disk_history = deque(maxlen=max_size)
        self.timestamps = deque(maxlen=max_size)
        
    def add_metrics(self, metrics: Dict[str, Any]):
        """Добавить новые метрики в историю"""
        timestamp = datetime.fromisoformat(metrics['timestamp'])
        self.timestamps.append(timestamp)
        
        self.cpu_history.append(metrics['cpu_percent'])
        self.memory_history.append(metrics['memory']['percent'])
        self.disk_history.append(metrics['disk']['percent'])
    
    def get_recent(self, count: int = None) -> Dict[str, List]:
        """Получить последние N точек истории"""
        if count is None or count > len(self.timestamps):
            count = len(self.timestamps)
        
        start_idx = len(self.timestamps) - count
        
        return {
            'timestamps': list(self.timestamps)[start_idx:],
            'cpu': list(self.cpu_history)[start_idx:],
            'memory': list(self.memory_history)[start_idx:],
            'disk': list(self.disk_history)[start_idx:],
        }
    
    def save_to_csv(self, filename: Path):
        """Сохранить историю в CSV файл"""
        with open(filename, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['Timestamp', 'CPU %', 'Memory %', 'Disk %'])
            
            for ts, cpu, mem, disk in zip(
                self.timestamps,
                self.cpu_history,
                self.memory_history,
                self.disk_history
            ):
                writer.writerow([ts.isoformat(), cpu, mem, disk])

# ==================== СИСТЕМА ОПОВЕЩЕНИЙ ====================

class AlertSystem:
    """Система оповещений о превышении порогов"""
    
    def __init__(self):
        self.alerts = []
        self.active_alerts = set()
        
    def check_metrics(self, metrics: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Проверить метрики на превышение порогов"""
        new_alerts = []
        timestamp = int(time.time())
        
        # Проверка CPU
        cpu_percent = metrics['cpu_percent']
        if cpu_percent > Config.ALERT_THRESHOLDS['cpu_percent']:
            alert_id = f"cpu_{timestamp}"
            if alert_id not in self.active_alerts:
                alert = {
                    'id': alert_id,
                    'type': 'cpu',
                    'message': f"Высокая загрузка CPU: {cpu_percent:.1f}%",
                    'value': cpu_percent,
                    'threshold': Config.ALERT_THRESHOLDS['cpu_percent'],
                    'timestamp': metrics['timestamp']
                }
                new_alerts.append(alert)
                self.active_alerts.add(alert_id)
        
        # Проверка памяти
        memory_percent = metrics['memory']['percent']
        if memory_percent > Config.ALERT_THRESHOLDS['memory_percent']:
            alert_id = f"mem_{timestamp}"
            if alert_id not in self.active_alerts:
                alert = {
                    'id': alert_id,
                    'type': 'memory',
                    'message': f"Высокое использование памяти: {memory_percent:.1f}%",
                    'value': memory_percent,
                    'threshold': Config.ALERT_THRESHOLDS['memory_percent'],
                    'timestamp': metrics['timestamp']
                }
                new_alerts.append(alert)
                self.active_alerts.add(alert_id)
        
        # Проверка диска
        disk_percent = metrics['disk']['percent']
        if disk_percent > Config.ALERT_THRESHOLDS['disk_percent']:
            alert_id = f"disk_{timestamp}"
            if alert_id not in self.active_alerts:
                alert = {
                    'id': alert_id,
                    'type': 'disk',
                    'message': f"Мало свободного места на диске: {disk_percent:.1f}%",
                    'value': disk_percent,
                    'threshold': Config.ALERT_THRESHOLDS['disk_percent'],
                    'timestamp': metrics['timestamp']
                }
                new_alerts.append(alert)
                self.active_alerts.add(alert_id)
        
        # Проверка температуры
        temperature = metrics.get('temperature')
        if temperature and temperature > Config.ALERT_THRESHOLDS['temperature']:
            alert_id = f"temp_{timestamp}"
            if alert_id not in self.active_alerts:
                alert = {
                    'id': alert_id,
                    'type': 'temperature',
                    'message': f"Высокая температура: {temperature:.1f}°C",
                    'value': temperature,
                    'threshold': Config.ALERT_THRESHOLDS['temperature'],
                    'timestamp': metrics['timestamp']
                }
                new_alerts.append(alert)
                self.active_alerts.add(alert_id)
        
        # Добавить новые оповещения в общий список
        self.alerts.extend(new_alerts)
        
        # Ограничить размер списка оповещений
        if len(self.alerts) > 100:
            self.alerts = self.alerts[-100:]
            
            # Очистить старые активные оповещения
            recent_ids = {a['id'] for a in self.alerts[-50:]}
            self.active_alerts = {aid for aid in self.active_alerts if aid in recent_ids}
        
        return new_alerts
    
    def get_recent_alerts(self, count: int = 10) -> List[Dict[str, Any]]:
        """Получить последние оповещения"""
        return self.alerts[-count:] if self.alerts else []

# ==================== ПРОСТОЙ КОНСОЛЬНЫЙ ИНТЕРФЕЙС ====================

class SimpleConsoleDashboard:
    """Упрощенный консольный дашборд без curses"""
    
    def __init__(self):
        self.running = False
        self.paused = False
        self.update_interval = Config.UPDATE_INTERVAL
        self.last_display_time = 0
        self.display_interval = 0.5  # Частота обновления дисплея
    
    def clear_screen(self):
        """Очистить экран консоли"""
        os.system('cls' if platform.system() == 'Windows' else 'clear')
    
    def format_bytes(self, bytes_value: int) -> str:
        """Форматировать байты в читаемый вид"""
        if bytes_value == 0:
            return "0 B"
        
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if bytes_value < 1024.0:
                return f"{bytes_value:.1f} {unit}"
            bytes_value /= 1024.0
        return f"{bytes_value:.1f} PB"
    
    def draw_progress_bar(self, percent: float, width: int = 50) -> str:
        """Нарисовать текстовый прогресс-бар"""
        percent = max(0, min(100, percent))  # Ограничить проценты
        filled = int((percent / 100) * width)
        bar = '█' * filled + '░' * (width - filled)
        
        # Цветовые коды для терминала
        if percent < 70:
            color_code = "\033[92m"  # Зеленый
        elif percent < 90:
            color_code = "\033[93m"  # Желтый
        else:
            color_code = "\033[91m"  # Красный
        
        reset_code = "\033[0m"
        return f"{color_code}{bar}{reset_code} {percent:6.1f}%"
    
    def draw_simple_graph(self, data: List[float], height: int = 10) -> str:
        """Нарисовать простой ASCII график"""
        if not data or len(data) < 2:
            return ""
        
        # Убедиться, что есть достаточно данных
        if len(data) < 10:
            data = data * (10 // len(data) + 1)  # Дублируем данные если их мало
        
        # Ограничиваем количество точек
        max_points = 50
        if len(data) > max_points:
            step = max(1, len(data) // max_points)
            data = data[::step][:max_points]
        
        max_val = max(data) if data else 1
        min_val = min(data) if data else 0
        
        # Избегаем деления на ноль
        if max_val == min_val:
            max_val = min_val + 0.1 if min_val == 0 else min_val * 1.1
        
        graph_chars = [' ', '▁', '▂', '▃', '▄', '▅', '▆', '▇', '█']
        
        lines = []
        for y in range(height, 0, -1):
            line = []
            threshold = (y / height) * (max_val - min_val) + min_val
            
            for value in data:
                if value >= threshold:
                    # Интенсивность в зависимости от значения
                    intensity = min(8, int((value - threshold) / (max_val - min_val) * 8))
                    line.append(graph_chars[intensity])
                else:
                    line.append(' ')
            
            lines.append(''.join(line))
        
        return '\n'.join(lines)
    
    def display_metrics(self, metrics: Dict[str, Any], history: MetricsHistory, alerts: AlertSystem):
        """Отобразить метрики в консоли"""
        self.clear_screen()
        
        print("=" * 80)
        print(f"🖥️  RESOURCE MONITOR v1.0 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        if self.paused:
            print("⏸️  PAUSED - Press 'p' to resume")
        print("=" * 80)
        
        # Системная информация
        sys_info = metrics.get('system', {})
        print(f"System: {sys_info.get('platform', 'Unknown')}")
        print(f"Host: {sys_info.get('hostname', 'Unknown')}")
        print(f"CPU: {sys_info.get('processor', 'Unknown')}")
        if 'cpu_cores' in sys_info:
            print(f"Cores: {sys_info['cpu_cores']} logical, {sys_info.get('cpu_cores_physical', '?')} physical")
        print("-" * 80)
        
        # CPU
        cpu_percent = metrics['cpu_percent']
        print(f"⚡ CPU Usage: {self.draw_progress_bar(cpu_percent)}")
        
        # Память
        mem = metrics['memory']
        mem_used_gb = mem['used'] / (1024**3)
        mem_total_gb = mem['total'] / (1024**3)
        print(f"💾 Memory: {self.draw_progress_bar(mem['percent'])}")
        print(f"     Used: {mem_used_gb:.1f} GB / {mem_total_gb:.1f} GB ({self.format_bytes(mem['used'])})")
        
        # Диск
        disk = metrics['disk']
        disk_used_gb = disk['used'] / (1024**3)
        disk_total_gb = disk['total'] / (1024**3)
        print(f"💿 Disk: {self.draw_progress_bar(disk['percent'])}")
        print(f"     Used: {disk_used_gb:.1f} GB / {disk_total_gb:.1f} GB ({self.format_bytes(disk['used'])})")
        
        # Температура
        temp = metrics.get('temperature')
        if temp:
            temp_bar = self.draw_progress_bar(min(100, temp * 1.5), 30)
            print(f"🌡️  Temperature: {temp:.1f}°C")
            print(f"     {temp_bar}")
        
        # Графики
        print("-" * 80)
        print("📊 History (last 50 points):")
        
        recent = history.get_recent(50)
        if recent['cpu'] and len(recent['cpu']) > 1:
            try:
                print("CPU Usage:")
                print(self.draw_simple_graph(recent['cpu'], height=5))
                print()
            except:
                print("CPU Usage: [Graph unavailable]")
                print()
        
        if recent['memory'] and len(recent['memory']) > 1:
            try:
                print("Memory Usage:")
                print(self.draw_simple_graph(recent['memory'], height=5))
                print()
            except:
                print("Memory Usage: [Graph unavailable]")
                print()
        
        # Оповещения
        recent_alerts = alerts.get_recent_alerts(3)
        if recent_alerts:
            print("🚨 Recent Alerts:")
            for alert in recent_alerts:
                try:
                    alert_time = datetime.fromisoformat(alert['timestamp']).strftime("%H:%M:%S")
                    print(f"  [{alert_time}] {alert['message']}")
                except:
                    print(f"  [??:??:??] {alert['message']}")
            print("-" * 80)
        
        # Подсказки
        print("\n" + "=" * 80)
        print("Controls: [q]uit  [p]ause  [a]lerts  [s]ettings  [r]efresh  [e]xport  [h]elp")
        print("=" * 80)
    
    def check_input(self):
        """Проверить ввод с клавиатуры (неблокирующий)"""
        if platform.system() == "Windows":
            # Для Windows
            if msvcrt.kbhit():
                try:
                    key = msvcrt.getch().decode('utf-8', errors='ignore').lower()
                    return key
                except:
                    return None
        else:
            # Для Linux/Mac
            try:
                import sys
                import select
                
                if select.select([sys.stdin], [], [], 0.01)[0]:
                    key = sys.stdin.read(1).lower()
                    return key
            except:
                pass
        
        return None
    
    def display_alerts(self, alerts: AlertSystem):
        """Отобразить все оповещения"""
        self.clear_screen()
        
        print("=" * 80)
        print("🚨 ALERT HISTORY")
        print("=" * 80)
        
        all_alerts = alerts.get_recent_alerts(100)
        
        if not all_alerts:
            print("No alerts yet.")
        else:
            print(f"Showing {len(all_alerts)} recent alerts:\n")
            
            for i, alert in enumerate(reversed(all_alerts), 1):
                try:
                    alert_time = datetime.fromisoformat(alert['timestamp']).strftime("%Y-%m-%d %H:%M:%S")
                except:
                    alert_time = "??:??:??"
                
                # Цветовое кодирование
                if alert['type'] == 'cpu':
                    color_code = "\033[91m"  # Красный
                elif alert['type'] == 'memory':
                    color_code = "\033[93m"  # Желтый
                elif alert['type'] == 'disk':
                    color_code = "\033[94m"  # Синий
                else:
                    color_code = "\033[95m"  # Пурпурный
                
                reset_code = "\033[0m"
                
                print(f"{i:3d}. {color_code}[{alert_time}]{reset_code} {alert['message']}")
        
        print("\n" + "=" * 80)
        print("Press any key to return...")
        
        # Ожидание любой клавиши
        while True:
            key = self.check_input()
            if key:
                break
            time.sleep(0.1)
    
    def display_settings(self):
        """Отобразить настройки"""
        self.clear_screen()
        
        print("=" * 80)
        print("⚙️ SETTINGS")
        print("=" * 80)
        
        print("\nAlert Thresholds:")
        for key, value in Config.ALERT_THRESHOLDS.items():
            print(f"  {key}: {value}")
        
        print(f"\nUpdate Interval: {Config.UPDATE_INTERVAL} seconds")
        print(f"History Size: {Config.HISTORY_SIZE} points")
        
        print("\n" + "=" * 80)
        print("Press any key to return...")
        
        # Ожидание любой клавиши
        while True:
            key = self.check_input()
            if key:
                break
            time.sleep(0.1)
    
    def display_help(self):
        """Отобразить справку"""
        self.clear_screen()
        
        print("=" * 80)
        print("📖 HELP - Resource Monitor")
        print("=" * 80)
        
        print("\nKeyboard Shortcuts:")
        print("  q - Quit application")
        print("  p - Pause/Resume monitoring")
        print("  a - View alert history")
        print("  s - View settings")
        print("  r - Force refresh display")
        print("  e - Export data to CSV")
        print("  h - Show this help")
        
        print("\nWeb Interface:")
        print(f"  Open http://localhost:8080 in your browser")
        print("  (if started with web mode)")
        
        print("\nFeatures:")
        print("  • Real-time CPU, memory, disk monitoring")
        print("  • Alert system for threshold breaches")
        print("  • History graphs in console")
        print("  • Web dashboard with interactive charts")
        print("  • Data export to CSV")
        
        print("\n" + "=" * 80)
        print("Press any key to return...")
        
        # Ожидание любой клавиши
        while True:
            key = self.check_input()
            if key:
                break
            time.sleep(0.1)
    
    def run(self, metrics_queue: queue.Queue, alert_system: AlertSystem):
        """Запустить консольный интерфейс"""
        self.running = True
        
        history = MetricsHistory()
        last_display = 0
        current_view = 'main'  # main, alerts, settings, help
        
        print("Starting console dashboard...")
        print("Press 'q' to quit, 'h' for help")
        time.sleep(1)
        
        while self.running:
            current_time = time.time()
            
            # Получить последние метрики
            try:
                metrics = metrics_queue.get_nowait()
                if not self.paused:
                    history.add_metrics(metrics)
            except queue.Empty:
                metrics = None
            
            # Проверить ввод
            key = self.check_input()
            
            if key:
                if current_view == 'main':
                    if key == 'q':
                        self.running = False
                        break
                    elif key == 'p':
                        self.paused = not self.paused
                        print(f"\n{'⏸️  Paused' if self.paused else '▶️  Resumed'}")
                        time.sleep(0.5)
                    elif key == 'a':
                        current_view = 'alerts'
                    elif key == 's':
                        current_view = 'settings'
                    elif key == 'r':
                        # Принудительное обновление
                        pass
                    elif key == 'e':
                        # Экспорт
                        try:
                            export_file = Config.DATA_DIR / f"export-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
                            history.save_to_csv(export_file)
                            print(f"\n✓ Data exported to: {export_file}")
                            time.sleep(1)
                        except Exception as e:
                            print(f"\n❌ Export failed: {e}")
                            time.sleep(1)
                    elif key == 'h':
                        current_view = 'help'
                
                elif current_view in ['alerts', 'settings', 'help']:
                    current_view = 'main'  # Вернуться в главное меню
            
            # Отобразить текущий вид
            if current_time - last_display > self.display_interval:
                if current_view == 'main' and metrics:
                    self.display_metrics(metrics, history, alert_system)
                    last_display = current_time
                elif current_view == 'alerts':
                    self.display_alerts(alert_system)
                    current_view = 'main'  # Автоматически возвращаемся после просмотра
                elif current_view == 'settings':
                    self.display_settings()
                    current_view = 'main'  # Автоматически возвращаемся после просмотра
                elif current_view == 'help':
                    self.display_help()
                    current_view = 'main'  # Автоматически возвращаемся после просмотра
            
            # Небольшая задержка для уменьшения нагрузки на CPU
            time.sleep(0.05)

# ==================== ВЕБ-СЕРВЕР ====================

class WebHandler(http.server.SimpleHTTPRequestHandler):
    """Обработчик HTTP-запросов для веб-интерфейса"""
    
    monitor = None  # Будет установлено извне
    
    def log_message(self, format, *args):
        """Отключить логирование доступа"""
        pass
    
    def do_GET(self):
        """Обработка GET-запросов"""
        parsed_path = urllib.parse.urlparse(self.path)
        
        if parsed_path.path == '/':
            self.send_html_response(self.get_index_html())
        elif parsed_path.path == '/metrics':
            self.send_json_response(self.get_metrics())
        elif parsed_path.path == '/history':
            self.send_json_response(self.get_history())
        elif parsed_path.path == '/alerts':
            self.send_json_response(self.get_alerts())
        elif parsed_path.path == '/export':
            self.handle_export()
        elif parsed_path.path == '/health':
            self.send_json_response({'status': 'ok', 'timestamp': datetime.now().isoformat()})
        else:
            self.send_error(404, "Not Found")
    
    def send_html_response(self, content: str):
        """Отправить HTML ответ"""
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(content.encode('utf-8'))))
        self.end_headers()
        self.wfile.write(content.encode('utf-8'))
    
    def send_json_response(self, data: Dict[str, Any]):
        """Отправить JSON ответ"""
        content = json.dumps(data, indent=2, default=str).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)
    
    def get_index_html(self) -> str:
        """Генерация HTML страницы"""
        # Упрощенный HTML без Chart.js для надежности
        return '''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Resource Monitor</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, #1a2980, #26d0ce);
            color: #333;
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            max-width: 1400px;
            margin: 0 auto;
            background: rgba(255, 255, 255, 0.95);
            border-radius: 20px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            overflow: hidden;
        }
        header {
            background: linear-gradient(135deg, #667eea, #764ba2);
            color: white;
            padding: 25px;
            text-align: center;
        }
        h1 {
            font-size: 2.5em;
            margin-bottom: 10px;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 15px;
        }
        .stats-bar {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 15px;
            background: #f8f9fa;
            padding: 15px;
            border-bottom: 1px solid #dee2e6;
        }
        @media (max-width: 768px) {
            .stats-bar { grid-template-columns: repeat(2, 1fr); }
        }
        .stat-item {
            text-align: center;
            padding: 10px;
            background: white;
            border-radius: 10px;
            box-shadow: 0 3px 10px rgba(0,0,0,0.05);
        }
        .stat-value {
            font-size: 1.5em;
            font-weight: bold;
            color: #667eea;
        }
        .stat-label {
            font-size: 0.9em;
            color: #666;
            margin-top: 5px;
        }
        .dashboard {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(350px, 1fr));
            gap: 20px;
            padding: 25px;
        }
        .card {
            background: white;
            border-radius: 15px;
            padding: 20px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.08);
            border: 1px solid #e9ecef;
        }
        .card-header {
            font-size: 1.2em;
            font-weight: 600;
            color: #2d3748;
            margin-bottom: 15px;
            padding-bottom: 10px;
            border-bottom: 2px solid #e9ecef;
            display: flex;
            justify-content: space-between;
        }
        .progress-container {
            margin: 15px 0;
        }
        .progress-label {
            display: flex;
            justify-content: space-between;
            margin-bottom: 8px;
            font-weight: 500;
        }
        .progress-bar {
            height: 20px;
            background: #e9ecef;
            border-radius: 10px;
            overflow: hidden;
        }
        .progress-fill {
            height: 100%;
            border-radius: 10px;
            transition: width 0.5s ease;
        }
        .cpu-progress { background: linear-gradient(90deg, #4CAF50, #8BC34A); }
        .mem-progress { background: linear-gradient(90deg, #2196F3, #03A9F4); }
        .disk-progress { background: linear-gradient(90deg, #FF9800, #FFC107); }
        
        .details {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 10px;
            margin-top: 15px;
        }
        .detail-item {
            background: #f8f9fa;
            padding: 10px;
            border-radius: 8px;
            text-align: center;
        }
        .detail-value {
            font-size: 1.1em;
            font-weight: bold;
            color: #2d3748;
        }
        .detail-label {
            font-size: 0.8em;
            color: #718096;
            margin-top: 3px;
        }
        
        .simple-graph {
            height: 80px;
            margin-top: 15px;
            background: #f8f9fa;
            border-radius: 8px;
            padding: 10px;
            position: relative;
            overflow: hidden;
        }
        .graph-line {
            position: absolute;
            bottom: 0;
            left: 0;
            right: 0;
            height: 2px;
            background: rgba(0,0,0,0.1);
        }
        
        .alerts-container {
            max-height: 200px;
            overflow-y: auto;
            margin-top: 10px;
        }
        .alert {
            padding: 10px;
            margin-bottom: 8px;
            border-radius: 8px;
            font-size: 0.9em;
            animation: slideIn 0.3s ease;
        }
        .critical { background: #fed7d7; border-left: 4px solid #e53e3e; }
        .warning { background: #feebc8; border-left: 4px solid #dd6b20; }
        .info { background: #c3dafe; border-left: 4px solid #3182ce; }
        
        .controls {
            display: flex;
            justify-content: center;
            gap: 10px;
            padding: 20px;
            background: #f8f9fa;
            border-top: 1px solid #dee2e6;
        }
        button {
            padding: 10px 20px;
            border: none;
            border-radius: 8px;
            background: linear-gradient(135deg, #667eea, #764ba2);
            color: white;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.3s;
        }
        button:hover {
            transform: translateY(-2px);
            box-shadow: 0 5px 15px rgba(102, 126, 234, 0.4);
        }
        
        @keyframes slideIn {
            from { opacity: 0; transform: translateY(10px); }
            to { opacity: 1; transform: translateY(0); }
        }
        @keyframes pulse {
            0% { opacity: 1; }
            50% { opacity: 0.7; }
            100% { opacity: 1; }
        }
        .updating {
            animation: pulse 1s infinite;
        }
        
        .status-dot {
            display: inline-block;
            width: 8px;
            height: 8px;
            border-radius: 50%;
            margin-right: 5px;
        }
        .active { background: #48bb78; }
        .paused { background: #ed8936; }
        .error { background: #e53e3e; }
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>📊 Resource Monitor</h1>
            <div style="margin-top: 10px;">
                <span class="status-dot active" id="status-dot"></span>
                <span id="status-text">Connected</span> | 
                Last update: <span id="update-time">--:--:--</span>
            </div>
        </header>
        
        <div class="stats-bar">
            <div class="stat-item">
                <div class="stat-value" id="cpu-stat">0%</div>
                <div class="stat-label">CPU</div>
            </div>
            <div class="stat-item">
                <div class="stat-value" id="mem-stat">0%</div>
                <div class="stat-label">Memory</div>
            </div>
            <div class="stat-item">
                <div class="stat-value" id="disk-stat">0%</div>
                <div class="stat-label">Disk</div>
            </div>
            <div class="stat-item">
                <div class="stat-value" id="temp-stat">N/A</div>
                <div class="stat-label">Temperature</div>
            </div>
        </div>
        
        <div class="dashboard">
            <!-- CPU Card -->
            <div class="card">
                <div class="card-header">
                    <span>⚡ CPU Usage</span>
                    <span id="cpu-percent">0%</span>
                </div>
                <div class="progress-container">
                    <div class="progress-label">
                        <span>Current Load</span>
                        <span id="cpu-detailed">0%</span>
                    </div>
                    <div class="progress-bar">
                        <div id="cpu-bar" class="progress-fill cpu-progress" style="width: 0%"></div>
                    </div>
                </div>
                <div class="simple-graph" id="cpu-graph">
                    <div class="graph-line"></div>
                </div>
            </div>
            
            <!-- Memory Card -->
            <div class="card">
                <div class="card-header">
                    <span>💾 Memory</span>
                    <span id="mem-percent">0%</span>
                </div>
                <div class="progress-container">
                    <div class="progress-label">
                        <span>Usage</span>
                        <span id="mem-detailed">0 GB / 0 GB</span>
                    </div>
                    <div class="progress-bar">
                        <div id="mem-bar" class="progress-fill mem-progress" style="width: 0%"></div>
                    </div>
                </div>
                <div class="simple-graph" id="mem-graph">
                    <div class="graph-line"></div>
                </div>
            </div>
            
            <!-- Disk Card -->
            <div class="card">
                <div class="card-header">
                    <span>💿 Disk</span>
                    <span id="disk-percent">0%</span>
                </div>
                <div class="progress-container">
                    <div class="progress-label">
                        <span>Usage</span>
                        <span id="disk-detailed">0 GB / 0 GB</span>
                    </div>
                    <div class="progress-bar">
                        <div id="disk-bar" class="progress-fill disk-progress" style="width: 0%"></div>
                    </div>
                </div>
                <div class="simple-graph" id="disk-graph">
                    <div class="graph-line"></div>
                </div>
            </div>
            
            <!-- Alerts Card -->
            <div class="card">
                <div class="card-header">
                    <span>🚨 Alerts</span>
                    <span id="alert-count">0</span>
                </div>
                <div class="alerts-container" id="alerts-container">
                    <div class="alert info">No alerts. System normal.</div>
                </div>
            </div>
        </div>
        
        <div class="controls">
            <button onclick="refreshData()" id="refresh-btn">🔄 Refresh</button>
            <button onclick="exportData()">📥 Export</button>
        </div>
    </div>
    
    <script>
        let history = {
            cpu: [],
            memory: [],
            disk: []
        };
        
        function formatGB(bytes) {
            return (bytes / (1024 ** 3)).toFixed(1) + ' GB';
        }
        
        function drawSimpleGraph(containerId, data, color) {
            const container = document.getElementById(containerId);
            if (!container || data.length < 2) return;
            
            // Clear previous graph
            const oldCanvas = container.querySelector('canvas');
            if (oldCanvas) container.removeChild(oldCanvas);
            
            const canvas = document.createElement('canvas');
            container.appendChild(canvas);
            
            const width = container.clientWidth;
            const height = container.clientHeight;
            canvas.width = width;
            canvas.height = height;
            
            const ctx = canvas.getContext('2d');
            ctx.clearRect(0, 0, width, height);
            
            // Draw grid
            ctx.strokeStyle = '#e0e0e0';
            ctx.lineWidth = 1;
            
            // Horizontal lines
            for (let i = 0; i <= 4; i++) {
                const y = height - (i * height / 4);
                ctx.beginPath();
                ctx.moveTo(0, y);
                ctx.lineTo(width, y);
                ctx.stroke();
            }
            
            // Draw graph
            const max = Math.max(...data);
            const min = Math.min(...data);
            const range = max - min || 1;
            
            ctx.strokeStyle = color;
            ctx.lineWidth = 2;
            ctx.beginPath();
            
            const step = width / (data.length - 1);
            for (let i = 0; i < data.length; i++) {
                const x = i * step;
                const normalized = (data[i] - min) / range;
                const y = height - (normalized * height);
                
                if (i === 0) {
                    ctx.moveTo(x, y);
                } else {
                    ctx.lineTo(x, y);
                }
            }
            
            ctx.stroke();
        }
        
        async function fetchData() {
            try {
                const response = await fetch('/metrics');
                if (!response.ok) throw new Error('Network error');
                
                const data = await response.json();
                updateUI(data);
                
                const alertsResponse = await fetch('/alerts');
                const alertsData = await alertsResponse.json();
                updateAlerts(alertsData.alerts);
                
                // Update status
                document.getElementById('status-dot').className = 'status-dot active';
                document.getElementById('status-text').textContent = 'Connected';
                document.getElementById('update-time').textContent = 
                    new Date().toLocaleTimeString();
                
                // Update refresh button
                const btn = document.getElementById('refresh-btn');
                btn.classList.add('updating');
                setTimeout(() => btn.classList.remove('updating'), 500);
                
            } catch (error) {
                console.error('Fetch error:', error);
                document.getElementById('status-dot').className = 'status-dot error';
                document.getElementById('status-text').textContent = 'Disconnected';
            }
        }
        
        function updateUI(data) {
            // Update stats bar
            document.getElementById('cpu-stat').textContent = data.cpu_percent.toFixed(1) + '%';
            document.getElementById('mem-stat').textContent = data.memory.percent.toFixed(1) + '%';
            document.getElementById('disk-stat').textContent = data.disk.percent.toFixed(1) + '%';
            document.getElementById('temp-stat').textContent = data.temperature ? 
                data.temperature.toFixed(1) + '°C' : 'N/A';
            
            // CPU
            const cpuPercent = data.cpu_percent;
            document.getElementById('cpu-percent').textContent = cpuPercent.toFixed(1) + '%';
            document.getElementById('cpu-detailed').textContent = cpuPercent.toFixed(1) + '%';
            document.getElementById('cpu-bar').style.width = cpuPercent + '%';
            
            // Memory
            const memPercent = data.memory.percent;
            document.getElementById('mem-percent').textContent = memPercent.toFixed(1) + '%';
            document.getElementById('mem-detailed').textContent = 
                formatGB(data.memory.used) + ' / ' + formatGB(data.memory.total);
            document.getElementById('mem-bar').style.width = memPercent + '%';
            
            // Disk
            const diskPercent = data.disk.percent;
            document.getElementById('disk-percent').textContent = diskPercent.toFixed(1) + '%';
            document.getElementById('disk-detailed').textContent = 
                formatGB(data.disk.used) + ' / ' + formatGB(data.disk.total);
            document.getElementById('disk-bar').style.width = diskPercent + '%';
            
            // Update history and graphs
            history.cpu.push(cpuPercent);
            history.memory.push(memPercent);
            history.disk.push(diskPercent);
            
            // Keep last 50 points
            if (history.cpu.length > 50) {
                history.cpu = history.cpu.slice(-50);
                history.memory = history.memory.slice(-50);
                history.disk = history.disk.slice(-50);
            }
            
            // Draw graphs
            drawSimpleGraph('cpu-graph', history.cpu, '#4CAF50');
            drawSimpleGraph('mem-graph', history.memory, '#2196F3');
            drawSimpleGraph('disk-graph', history.disk, '#FF9800');
        }
        
        function updateAlerts(alerts) {
            const container = document.getElementById('alerts-container');
            const countElement = document.getElementById('alert-count');
            
            countElement.textContent = alerts.length;
            
            if (alerts.length === 0) {
                container.innerHTML = '<div class="alert info">No alerts. System normal.</div>';
                return;
            }
            
            let html = '';
            alerts.slice(-5).reverse().forEach(alert => {
                const time = new Date(alert.timestamp).toLocaleTimeString();
                const date = new Date(alert.timestamp).toLocaleDateString();
                
                let alertClass = 'alert ';
                if (alert.type === 'cpu' || alert.type === 'temperature') {
                    alertClass += 'critical';
                } else if (alert.value > alert.threshold * 1.1) {
                    alertClass += 'warning';
                } else {
                    alertClass += 'info';
                }
                
                html += `
                    <div class="${alertClass}">
                        <strong>${date} ${time}</strong><br>
                        ${alert.message}
                    </div>
                `;
            });
            
            container.innerHTML = html;
        }
        
        async function exportData() {
            try {
                const response = await fetch('/export');
                if (!response.ok) throw new Error('Export failed');
                
                const blob = await response.blob();
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `system-metrics-${new Date().toISOString().slice(0,10)}.csv`;
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                window.URL.revokeObjectURL(url);
                
                alert('Data exported successfully!');
            } catch (error) {
                alert('Error exporting data: ' + error.message);
            }
        }
        
        function refreshData() {
            fetchData();
        }
        
        // Initial load
        fetchData();
        
        // Auto-refresh every 2 seconds
        setInterval(fetchData, 2000);
    </script>
</body>
</html>'''
    
    def get_metrics(self) -> Dict[str, Any]:
        """Получить текущие метрики"""
        if self.monitor:
            return self.monitor.get_current_metrics()
        return {}
    
    def get_history(self) -> Dict[str, Any]:
        """Получить историю метрик"""
        if self.monitor and hasattr(self.monitor, 'history'):
            return {
                'history': self.monitor.history.get_recent(100),
                'count': len(self.monitor.history.timestamps)
            }
        return {'history': {}, 'count': 0}
    
    def get_alerts(self) -> Dict[str, Any]:
        """Получить оповещения"""
        if self.monitor and hasattr(self.monitor, 'alert_system'):
            return {
                'alerts': self.monitor.alert_system.get_recent_alerts(50),
                'count': len(self.monitor.alert_system.alerts)
            }
        return {'alerts': [], 'count': 0}
    
    def handle_export(self):
        """Обработка запроса на экспорт данных"""
        if not self.monitor:
            self.send_error(500, "Monitor not initialized")
            return
        
        try:
            # Создать временный файл для экспорта
            export_file = Config.DATA_DIR / f"export-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
            self.monitor.history.save_to_csv(export_file)
            
            # Отправить файл
            with open(export_file, 'rb') as f:
                content = f.read()
            
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv')
            self.send_header('Content-Disposition', f'attachment; filename="{export_file.name}"')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            
            # Удалить временный файл
            try:
                export_file.unlink()
            except:
                pass
            
        except Exception as e:
            self.send_error(500, f"Export failed: {str(e)}")

class WebServer:
    """Класс для управления веб-сервером"""
    
    def __init__(self, monitor, host='localhost', port=8080):
        self.monitor = monitor
        self.host = host
        self.port = port
        self.server = None
        self.thread = None
    
    def start(self):
        """Запустить веб-сервер в отдельном потоке"""
        WebHandler.monitor = self.monitor
        
        def run_server():
            try:
                with socketserver.TCPServer((self.host, self.port), WebHandler) as httpd:
                    self.server = httpd
                    print(f"🌐 Web server started at http://{self.host}:{self.port}")
                    print("   Press Ctrl+C to stop")
                    httpd.serve_forever()
            except OSError as e:
                print(f"❌ Failed to start web server: {e}")
                print(f"   Port {self.port} might be in use")
                print("   Try using a different port with --port option")
        
        self.thread = threading.Thread(target=run_server, daemon=True)
        self.thread.start()
    
    def stop(self):
        """Остановить веб-сервер"""
        if self.server:
            self.server.shutdown()

# ==================== ГЛАВНЫЙ КЛАСС МОНИТОРА ====================

class ResourceMonitor:
    """Главный класс системы мониторинга"""
    
    def __init__(self):
        Config.ensure_data_dir()
        Config.load_config()
        
        self.metrics_queue = queue.Queue(maxsize=10)
        self.history = MetricsHistory()
        self.alert_system = AlertSystem()
        self.metrics_collector = SystemMetrics()
        self.console_dashboard = SimpleConsoleDashboard()
        self.web_server = WebServer(self)
        
        self.running = False
        self.collector_thread = None
        self.current_metrics = {}
        
        # Обработка сигналов для корректного завершения
        signal.signal(signal.SIGINT, self.handle_signal)
        signal.signal(signal.SIGTERM, self.handle_signal)
    
    def handle_signal(self, signum, frame):
        """Обработка сигналов завершения"""
        print(f"\nReceived signal {signum}, shutting down...")
        self.stop()
    
    def collect_metrics(self):
        """Поток для сбора метрик"""
        last_save = time.time()
        save_interval = 60  # Сохранять каждые 60 секунд
        
        while self.running:
            try:
                # Собрать метрики
                metrics = self.metrics_collector.get_all_metrics()
                self.current_metrics = metrics
                
                # Проверить на оповещения
                new_alerts = self.alert_system.check_metrics(metrics)
                if new_alerts:
                    for alert in new_alerts:
                        print(f"⚠️  ALERT: {alert['message']}")
                
                # Добавить в историю
                self.history.add_metrics(metrics)
                
                # Отправить в очередь для консольного интерфейса
                try:
                    self.metrics_queue.put_nowait(metrics)
                except queue.Full:
                    # Очистить очередь если она переполнена
                    try:
                        self.metrics_queue.get_nowait()
                    except queue.Empty:
                        pass
                    self.metrics_queue.put_nowait(metrics)
                
                # Периодическое сохранение
                current_time = time.time()
                if current_time - last_save > save_interval:
                    self.save_current_state()
                    last_save = current_time
                
                # Задержка перед следующим сбором
                time.sleep(Config.UPDATE_INTERVAL)
                
            except Exception as e:
                print(f"Error in metrics collection: {e}")
                time.sleep(1)
    
    def save_current_state(self):
        """Сохранить текущее состояние"""
        try:
            # Сохранить историю
            export_file = Config.DATA_DIR / f"auto-save-{datetime.now().strftime('%Y%m%d-%H%M')}.csv"
            self.history.save_to_csv(export_file)
            
            # Сохранить конфигурацию
            Config.save_config()
            
        except Exception as e:
            print(f"Error saving state: {e}")
    
    def get_current_metrics(self) -> Dict[str, Any]:
        """Получить текущие метрики (для веб-интерфейса)"""
        return self.current_metrics if self.current_metrics else self.metrics_collector.get_all_metrics()
    
    def run_console(self):
        """Запустить в консольном режиме"""
        print("=" * 60)
        print("🖥️  RESOURCE MONITOR v1.0")
        print("=" * 60)
        print("Starting in console mode...")
        print("Press 'q' to quit, 'h' for help")
        print("-" * 60)
        
        self.running = True
        self.collector_thread = threading.Thread(target=self.collect_metrics, daemon=True)
        self.collector_thread.start()
        
        # Запустить консольный интерфейс
        self.console_dashboard.run(self.metrics_queue, self.alert_system)
        
        self.stop()
    
    def run_web(self):
        """Запустить в веб-режиме"""
        print("=" * 60)
        print("🖥️  RESOURCE MONITOR v1.0")
        print("=" * 60)
        print("Starting in web mode...")
        
        self.running = True
        self.collector_thread = threading.Thread(target=self.collect_metrics, daemon=True)
        self.collector_thread.start()
        
        self.web_server.start()
        
        try:
            # Держать основной поток активным
            print(f"🌐 Web interface: http://{self.web_server.host}:{self.web_server.port}")
            print("📊 Console output is disabled in web-only mode")
            print("🛑 Press Ctrl+C to stop")
            print("-" * 60)
            
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nShutting down...")
        finally:
            self.stop()
    
    def run_both(self):
        """Запустить оба режима одновременно"""
        print("=" * 60)
        print("🖥️  RESOURCE MONITOR v1.0")
        print("=" * 60)
        
        self.running = True
        self.collector_thread = threading.Thread(target=self.collect_metrics, daemon=True)
        self.collector_thread.start()
        
        self.web_server.start()
        
        # Запустить консольный интерфейс в главном потоке
        print(f"🌐 Web interface: http://{self.web_server.host}:{self.web_server.port}")
        print("💻 Console interface: active")
        print("🛑 Press 'q' in console or Ctrl+C to stop")
        print("-" * 60)
        
        self.console_dashboard.run(self.metrics_queue, self.alert_system)
        
        self.stop()
    
    def stop(self):
        """Остановить монитор"""
        self.running = False
        self.console_dashboard.running = False
        self.web_server.stop()
        
        if self.collector_thread:
            self.collector_thread.join(timeout=2)
        
        # Финализация
        self.save_current_state()
        print("\n" + "=" * 60)
        print("Resource Monitor stopped.")
        print("=" * 60)

# ==================== ТОЧКА ВХОДА ====================

def main():
    """Главная функция"""
    import argparse
    
    parser = argparse.ArgumentParser(
        description='Resource Monitor - система мониторинга ресурсов ПК',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  %(prog)s                  # Запустить оба режима (по умолчанию)
  %(prog)s --mode console   # Только консольный режим
  %(prog)s --mode web       # Только веб-интерфейс
  %(prog)s --port 9000      # Веб-интерфейс на порту 9000
  %(prog)s --interval 2.0   # Обновление каждые 2 секунды
        '''
    )
    
    parser.add_argument('--mode', choices=['console', 'web', 'both'], default='both',
                       help='Режим работы (по умолчанию: both)')
    parser.add_argument('--port', type=int, default=8080,
                       help='Порт для веб-сервера (по умолчанию: 8080)')
    parser.add_argument('--interval', type=float, default=1.0,
                       help='Интервал обновления метрик в секундах (по умолчанию: 1.0)')
    parser.add_argument('--host', default='localhost',
                       help='Хост для веб-сервера (по умолчанию: localhost)')
    
    args = parser.parse_args()
    
    # Обновить конфигурацию из аргументов командной строки
    Config.UPDATE_INTERVAL = args.interval
    
    # Создать и запустить монитор
    monitor = ResourceMonitor()
    monitor.web_server.host = args.host
    monitor.web_server.port = args.port
    
    try:
        if args.mode == 'console':
            monitor.run_console()
        elif args.mode == 'web':
            monitor.run_web()
        else:  # both
            monitor.run_both()
    except KeyboardInterrupt:
        print("\nInterrupted by user")
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        monitor.stop()

if __name__ == "__main__":
    main()