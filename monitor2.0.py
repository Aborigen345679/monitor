"""
Resource Monitor - Локальная система мониторинга ресурсов ПК
GUI версия с использованием Tkinter
"""

import os
import sys
import time
import json
import csv
import threading
import queue
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import Dict, List, Tuple, Optional, Any
import math
import platform
import subprocess
import signal
import random

# GUI импорты
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import matplotlib.animation as animation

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
    
    # Цвета для графиков
    COLORS = {
        'cpu': '#FF6B6B',
        'memory': '#4ECDC4',
        'disk': '#45B7D1',
        'temperature': '#FFA07A',
        'network': '#96CEB4'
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

# ==================== ДИСПЕТЧЕР ЗАДАЧ ====================

class TaskManager:
    """Класс для управления задачами (процессами)"""
    
    def __init__(self):
        self.use_psutil = False
        self.last_process_check = 0
        self.cached_processes = []
        self.cache_duration = 2.0  # Кешируем процессы на 2 секунды
        
        try:
            import psutil
            self.psutil = psutil
            self.use_psutil = True
        except ImportError:
            pass
    
    def get_processes(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Получить список процессов"""
        current_time = time.time()
        
        # Используем кешированные данные, если они свежие
        if current_time - self.last_process_check < self.cache_duration and self.cached_processes:
            return self.cached_processes[:limit]
        
        processes = []
        
        if self.use_psutil:
            try:
                # Получаем количество ядер для нормализации CPU%
                cpu_count = self.psutil.cpu_count(logical=True) or 1
                
                for proc in self.psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_percent', 'memory_info', 'status']):
                    try:
                        process_info = proc.info
                        process_name = process_info['name'].lower()
                        
                        # Пропускаем системные и неинтересные процессы
                        skip_processes = ['system idle process', 'idle', 'system', 'interrupts', 'dpc']
                        if any(skip in process_name for skip in skip_processes):
                            continue
                        
                        # Получаем CPU% для процесса (psutil уже дает нормализованные значения)
                        cpu_percent = process_info['cpu_percent']
                        
                        # psutil уже нормализует значения, но на всякий случай ограничиваем
                        if cpu_percent > 1000:  # Нереально высокое значение
                            continue
                        
                        # Для многопроцессорных систем значения могут быть >100%
                        # Нормализуем к 100% для отображения
                        display_cpu = min(cpu_percent, 100.0)
                        
                        # Рассчитываем использование памяти
                        memory_mb = 0
                        if process_info['memory_info']:
                            memory_mb = process_info['memory_info'].rss / (1024 * 1024)
                        
                        processes.append({
                            'pid': process_info['pid'],
                            'name': process_info['name'],
                            'cpu_percent': display_cpu,  # Отображаем нормализованное значение
                            'cpu_percent_raw': cpu_percent,  # Сохраняем оригинальное значение
                            'memory_percent': process_info['memory_percent'] or 0,
                            'memory_mb': memory_mb,
                            'status': process_info['status'] if process_info['status'] else 'running',
                            'is_system': any(sys_proc in process_name for sys_proc in ['system', 'svchost', 'services', 'lsass', 'wininit'])
                        })
                    except (self.psutil.NoSuchProcess, self.psutil.AccessDenied, KeyError):
                        continue
                    
                    if len(processes) >= limit * 2:  # Собираем больше, потом отфильтруем
                        break
                
                # Сортировка по использованию CPU (по убыванию)
                processes.sort(key=lambda x: x['cpu_percent_raw'], reverse=True)
                
                # Фильтруем процессы с нулевой загрузкой CPU (кроме топ-10)
                filtered_processes = []
                for i, proc in enumerate(processes):
                    if i < 10 or proc['cpu_percent'] > 0.1 or proc['memory_mb'] > 10:
                        filtered_processes.append(proc)
                    if len(filtered_processes) >= limit:
                        break
                
                # Кешируем результаты
                self.cached_processes = filtered_processes
                self.last_process_check = current_time
                
                return filtered_processes
            except Exception as e:
                print(f"Error getting processes with psutil: {e}")
                # Продолжаем с fallback методами
        
        # Fallback для Windows без psutil
        if platform.system() == "Windows":
            try:
                # Используем PowerShell для получения более точных данных
                ps_command = '''
                Get-Process | Where-Object {$_.ProcessName -notmatch "Idle|System"} | 
                Select-Object Id, ProcessName, CPU, WorkingSet, 
                @{Name="CPUPercent";Expression={$_.CPU / (Get-WmiObject Win32_Processor).NumberOfLogicalProcessors}} |
                Sort-Object CPUPercent -Descending |
                Select-Object -First 20 |
                ConvertTo-Json
                '''
                
                result = subprocess.run(
                    ['powershell', '-Command', ps_command],
                    capture_output=True,
                    text=True,
                    timeout=3
                )
                
                if result.returncode == 0 and result.stdout.strip():
                    try:
                        power_shell_data = json.loads(result.stdout)
                        if isinstance(power_shell_data, list):
                            for proc_data in power_shell_data:
                                processes.append({
                                    'pid': proc_data.get('Id', 0),
                                    'name': proc_data.get('ProcessName', 'Unknown') + '.exe',
                                    'cpu_percent': float(proc_data.get('CPUPercent', 0)),
                                    'cpu_percent_raw': float(proc_data.get('CPUPercent', 0)),
                                    'memory_percent': 0,
                                    'memory_mb': float(proc_data.get('WorkingSet', 0)) / (1024 * 1024),
                                    'status': 'running',
                                    'is_system': False
                                })
                    except json.JSONDecodeError:
                        pass
                
                # Если PowerShell не сработал, пробуем wmic
                if not processes:
                    output = subprocess.check_output(
                        'wmic process where "Name!=\'System Idle Process\' and Name!=\'System\'" get ProcessId,Name,WorkingSetSize /format:csv',
                        shell=True,
                        text=True,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW
                    ).strip().split('\n')
                    
                    for line in output[1:]:  # Пропускаем заголовок
                        parts = [p.strip() for p in line.split(',')]
                        if len(parts) >= 3:
                            try:
                                pid = int(parts[-3]) if parts[-3].isdigit() else 0
                                name = parts[-2]
                                memory_bytes = int(parts[-1]) if parts[-1].isdigit() else 0
                                
                                # Для wmic CPU получить сложнее, используем упрощенный подход
                                cpu_percent = random.uniform(0.1, 5.0)  # Демо-значение
                                
                                processes.append({
                                    'pid': pid,
                                    'name': name,
                                    'cpu_percent': cpu_percent,
                                    'cpu_percent_raw': cpu_percent,
                                    'memory_percent': 0,
                                    'memory_mb': memory_bytes / (1024 * 1024),
                                    'status': 'running',
                                    'is_system': 'system' in name.lower() or 'svchost' in name.lower()
                                })
                            except (ValueError, IndexError):
                                continue
                
                # Кешируем результаты
                self.cached_processes = processes[:limit]
                self.last_process_check = current_time
                
                return processes[:limit]
            except Exception as e:
                print(f"Error getting processes with fallback: {e}")
        
        # Если ничего не получилось, вернуть демо-данные
        return self.get_demo_processes(limit)
    
    def get_demo_processes(self, limit: int) -> List[Dict[str, Any]]:
        """Возвращает демо-данные процессов"""
        demo_processes = [
            {'pid': 1001, 'name': 'System', 'cpu_percent': 2.5, 'cpu_percent_raw': 2.5, 'memory_percent': 15.2, 'memory_mb': 120, 'status': 'running', 'is_system': True},
            {'pid': 1002, 'name': 'svchost.exe', 'cpu_percent': 1.8, 'cpu_percent_raw': 1.8, 'memory_percent': 8.5, 'memory_mb': 67, 'status': 'running', 'is_system': True},
            {'pid': 1003, 'name': 'explorer.exe', 'cpu_percent': 1.2, 'cpu_percent_raw': 1.2, 'memory_percent': 6.3, 'memory_mb': 50, 'status': 'running', 'is_system': False},
            {'pid': 1004, 'name': 'chrome.exe', 'cpu_percent': 25.7, 'cpu_percent_raw': 25.7, 'memory_percent': 12.8, 'memory_mb': 101, 'status': 'running', 'is_system': False},
            {'pid': 1005, 'name': 'python.exe', 'cpu_percent': 18.3, 'cpu_percent_raw': 18.3, 'memory_percent': 5.4, 'memory_mb': 43, 'status': 'running', 'is_system': False},
            {'pid': 1006, 'name': 'Code.exe', 'cpu_percent': 8.9, 'cpu_percent_raw': 8.9, 'memory_percent': 7.1, 'memory_mb': 56, 'status': 'running', 'is_system': False},
            {'pid': 1007, 'name': 'Discord.exe', 'cpu_percent': 4.2, 'cpu_percent_raw': 4.2, 'memory_percent': 4.8, 'memory_mb': 38, 'status': 'running', 'is_system': False},
            {'pid': 1008, 'name': 'steam.exe', 'cpu_percent': 3.1, 'cpu_percent_raw': 3.1, 'memory_percent': 3.5, 'memory_mb': 28, 'status': 'running', 'is_system': False},
            {'pid': 1009, 'name': 'spotify.exe', 'cpu_percent': 2.7, 'cpu_percent_raw': 2.7, 'memory_percent': 2.9, 'memory_mb': 23, 'status': 'running', 'is_system': False},
            {'pid': 1010, 'name': 'firefox.exe', 'cpu_percent': 12.4, 'cpu_percent_raw': 12.4, 'memory_percent': 9.7, 'memory_mb': 77, 'status': 'running', 'is_system': False},
        ]
        
        # Добавляем немного случайности к демо-данным
        for proc in demo_processes:
            proc['cpu_percent'] += random.uniform(-0.5, 0.5)
            proc['cpu_percent'] = max(0.1, proc['cpu_percent'])
            proc['cpu_percent_raw'] = proc['cpu_percent']
            proc['memory_mb'] += random.uniform(-5, 5)
            proc['memory_mb'] = max(1, proc['memory_mb'])
        
        return demo_processes[:limit]

# ==================== СБОР МЕТРИК ====================

class SystemMetrics:
    """Класс для сбора системных метрик с использованием psutil"""
    
    def __init__(self):
        self.task_manager = TaskManager()
        self.last_cpu_percent = 0
        self.cpu_history = deque(maxlen=10)  # История для сглаживания
        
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
        """Получить использование CPU в процентах с сглаживанием"""
        if self.use_psutil:
            # Используем interval=None для мгновенного измерения
            current_cpu = self.psutil.cpu_percent(interval=None)
            
            # Сглаживаем значения с помощью скользящего среднего
            self.cpu_history.append(current_cpu)
            if len(self.cpu_history) > 0:
                smoothed_cpu = sum(self.cpu_history) / len(self.cpu_history)
            else:
                smoothed_cpu = current_cpu
            
            self.last_cpu_percent = smoothed_cpu
            return smoothed_cpu
        
        # Fallback метод для Windows без psutil
        try:
            if platform.system() == "Windows":
                import ctypes
                from ctypes import wintypes
                
                # Создаем структуры для работы с временем CPU
                class FILETIME(ctypes.Structure):
                    _fields_ = [
                        ("dwLowDateTime", wintypes.DWORD),
                        ("dwHighDateTime", wintypes.DWORD)
                    ]
                
                kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
                
                # Определяем функцию GetSystemTimes
                kernel32.GetSystemTimes.argtypes = [
                    ctypes.POINTER(FILETIME),  # lpIdleTime
                    ctypes.POINTER(FILETIME),  # lpKernelTime
                    ctypes.POINTER(FILETIME)   # lpUserTime
                ]
                
                idle_time = FILETIME()
                kernel_time = FILETIME()
                user_time = FILETIME()
                
                if kernel32.GetSystemTimes(ctypes.byref(idle_time), 
                                          ctypes.byref(kernel_time), 
                                          ctypes.byref(user_time)):
                    # Преобразуем FILETIME в 64-битное целое
                    def filetime_to_int(ft):
                        return (ft.dwHighDateTime << 32) + ft.dwLowDateTime
                    
                    idle = filetime_to_int(idle_time)
                    kernel = filetime_to_int(kernel_time)
                    user = filetime_to_int(user_time)
                    
                    # Вычисляем общее время и время простоя
                    total = kernel + user
                    
                    if total > 0:
                        cpu_percent = ((total - idle) / total) * 100
                        
                        # Ограничиваем значения от 0 до 100%
                        cpu_percent = max(0.0, min(100.0, cpu_percent))
                        
                        # Сглаживаем значения
                        self.cpu_history.append(cpu_percent)
                        if len(self.cpu_history) > 0:
                            smoothed_cpu = sum(self.cpu_history) / len(self.cpu_history)
                        else:
                            smoothed_cpu = cpu_percent
                        
                        self.last_cpu_percent = smoothed_cpu
                        return smoothed_cpu
        except Exception as e:
            print(f"Error getting CPU usage with fallback: {e}")
        
        # Возвращаем последнее известное значение или 0
        return self.last_cpu_percent
    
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
                from ctypes import wintypes
                
                kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
                
                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", wintypes.DWORD),
                        ("dwMemoryLoad", wintypes.DWORD),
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
                
                kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
                kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
                
                if kernel32.GlobalMemoryStatusEx(ctypes.byref(memory_status)):
                    total = memory_status.ullTotalPhys
                    available = memory_status.ullAvailPhys
                    used = total - available
                    percent = memory_status.dwMemoryLoad
                    
                    return {
                        'total': total,
                        'available': available,
                        'used': used,
                        'percent': float(percent)
                    }
        except Exception as e:
            print(f"Error getting memory info: {e}")
        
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
            try:
                disk = self.psutil.disk_usage('/')
                return {
                    'total': disk.total,
                    'free': disk.free,
                    'used': disk.used,
                    'percent': disk.percent
                }
            except:
                # Если корневой диск не доступен, пробуем диск C:
                disk = self.psutil.disk_usage('C:\\')
                return {
                    'total': disk.total,
                    'free': disk.free,
                    'used': disk.used,
                    'percent': disk.percent
                }
        
        try:
            if platform.system() == "Windows":
                import ctypes
                from ctypes import wintypes
                
                kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
                
                # Функция GetDiskFreeSpaceEx
                kernel32.GetDiskFreeSpaceExW.argtypes = [
                    wintypes.LPCWSTR,          # lpDirectoryName
                    ctypes.POINTER(ctypes.c_ulonglong),  # lpFreeBytesAvailableToCaller
                    ctypes.POINTER(ctypes.c_ulonglong),  # lpTotalNumberOfBytes
                    ctypes.POINTER(ctypes.c_ulonglong)   # lpTotalNumberOfFreeBytes
                ]
                kernel32.GetDiskFreeSpaceExW.restype = wintypes.BOOL
                
                free_bytes = ctypes.c_ulonglong(0)
                total_bytes = ctypes.c_ulonglong(0)
                total_free_bytes = ctypes.c_ulonglong(0)
                
                if kernel32.GetDiskFreeSpaceExW(
                    "C:\\",
                    ctypes.byref(free_bytes),
                    ctypes.byref(total_bytes),
                    ctypes.byref(total_free_bytes)
                ):
                    total = total_bytes.value
                    free = total_free_bytes.value
                    used = total - free
                    percent = (used / total) * 100 if total > 0 else 0
                    
                    return {
                        'total': total,
                        'free': free,
                        'used': used,
                        'percent': percent
                    }
        except Exception as e:
            print(f"Error getting disk info: {e}")
        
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
        
        # CPU - используем единый метод измерения со сглаживанием
        cpu_percent = self.get_cpu_usage()
        
        # Память
        memory = self.get_memory_info()
        
        # Диск
        disk = self.get_disk_info()
        
        # Температура
        temperature = self.get_temperature()
        
        # Сеть
        network = self.get_network_info()
        
        # Процессы
        processes = self.task_manager.get_processes(15)
        
        # Корректируем CPU процессов, чтобы они соответствовали общему CPU
        if processes and cpu_percent > 0:
            # Вычисляем суммарный CPU процессов
            total_process_cpu = sum(p['cpu_percent_raw'] for p in processes)
            
            # Если сумма процессов сильно отличается от общего CPU, корректируем масштаб
            if total_process_cpu > 0 and abs(total_process_cpu - cpu_percent) > 10:
                scale_factor = cpu_percent / total_process_cpu
                
                # Ограничиваем масштабирование разумными пределами
                if 0.5 < scale_factor < 2.0:
                    for proc in processes:
                        proc['cpu_percent'] = min(100.0, proc['cpu_percent_raw'] * scale_factor)
        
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
        else:
            system_info['cpu_cores'] = os.cpu_count() or 1
            system_info['cpu_cores_physical'] = os.cpu_count() or 1
        
        return {
            'timestamp': timestamp.isoformat(),
            'cpu_percent': cpu_percent,
            'memory': memory,
            'disk': disk,
            'temperature': temperature,
            'network': network,
            'processes': processes,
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

# ==================== ГРАФИЧЕСКИЙ ИНТЕРФЕЙС (Tkinter) ====================

class ResourceMonitorGUI:
    """Графический интерфейс приложения на Tkinter"""
    
    def __init__(self, monitor):
        self.monitor = monitor
        self.root = tk.Tk()
        self.root.title("Resource Monitor")
        self.root.geometry("1400x900")
        
        # Настроить иконку
        try:
            self.root.iconbitmap(default='icon.ico')
        except:
            pass
        
        # Стиль
        self.style = ttk.Style()
        self.style.theme_use('clam')
        self.setup_styles()
        
        # Переменные
        self.paused = tk.BooleanVar(value=False)
        self.dark_mode = tk.BooleanVar(value=False)
        
        # Создать интерфейс
        self.setup_ui()
        
        # Запустить обновление интерфейса
        self.running = True
        self.update_interval = 1000  # мс
        
        # Запустить первый апдейт
        self.root.after(100, self.update_ui)
    
    def setup_styles(self):
        """Настроить стили элементов"""
        # Цвета
        self.colors = {
            'bg': '#f0f0f0',
            'fg': '#333333',
            'accent': '#2196F3',
            'success': '#4CAF50',
            'warning': '#FF9800',
            'danger': '#F44336',
            'card_bg': '#ffffff',
            'border': '#dddddd'
        }
        
        # Настроить стили ttk
        self.style.configure('Title.TLabel', font=('Segoe UI', 24, 'bold'))
        self.style.configure('Subtitle.TLabel', font=('Segoe UI', 16, 'bold'))
        self.style.configure('Metric.TLabel', font=('Segoe UI', 12))
        self.style.configure('Value.TLabel', font=('Segoe UI', 14, 'bold'))
        
        # Прогресс-бары
        self.style.configure('CPU.Horizontal.TProgressbar', 
                           background=Config.COLORS['cpu'],
                           troughcolor=self.colors['border'])
        self.style.configure('Memory.Horizontal.TProgressbar', 
                           background=Config.COLORS['memory'],
                           troughcolor=self.colors['border'])
        self.style.configure('Disk.Horizontal.TProgressbar', 
                           background=Config.COLORS['disk'],
                           troughcolor=self.colors['border'])
    
    def format_bytes(self, bytes_value: int) -> str:
        """Форматировать байты в читаемый вид"""
        if bytes_value == 0:
            return "0 B"
        
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if bytes_value < 1024.0:
                return f"{bytes_value:.1f} {unit}"
            bytes_value /= 1024.0
        return f"{bytes_value:.1f} PB"
    
    def setup_ui(self):
        """Создать элементы интерфейса"""
        # Главный контейнер
        main_container = ttk.Frame(self.root, padding="10")
        main_container.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Настроить веса строк и столбцов
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main_container.columnconfigure(0, weight=1)
        
        # Заголовок
        title_frame = ttk.Frame(main_container)
        title_frame.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        title_frame.columnconfigure(0, weight=1)
        
        ttk.Label(title_frame, text="📊 Resource Monitor", 
                 style='Title.TLabel').grid(row=0, column=0, sticky=tk.W)
        
        # Панель управления
        control_frame = ttk.Frame(title_frame)
        control_frame.grid(row=0, column=1, sticky=tk.E)
        
        ttk.Button(control_frame, text="⏸️ Пауза", 
                  command=self.toggle_pause, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(control_frame, text="⚙️ Настройки", 
                  command=self.open_settings, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(control_frame, text="📥 Экспорт", 
                  command=self.export_data, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(control_frame, text="❌ Выход", 
                  command=self.quit_app, width=10).pack(side=tk.LEFT, padx=2)
        
        # Основная панель с метриками (верхний ряд)
        metrics_frame = ttk.Frame(main_container)
        metrics_frame.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        
        for i in range(3):
            metrics_frame.columnconfigure(i, weight=1)
        
        # Карточка CPU
        self.cpu_card = self.create_metric_card(
            metrics_frame, "⚡ CPU", "cpu_percent", Config.COLORS['cpu'], 0, 0
        )
        
        # Карточка памяти
        self.memory_card = self.create_metric_card(
            metrics_frame, "💾 Память", "memory_percent", Config.COLORS['memory'], 0, 1
        )
        
        # Карточка диска
        self.disk_card = self.create_metric_card(
            metrics_frame, "💿 Диск", "disk_percent", Config.COLORS['disk'], 0, 2
        )
        
        # Вторая строка: Температура и процессы
        second_row = ttk.Frame(main_container)
        second_row.grid(row=2, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        second_row.columnconfigure(0, weight=2)
        second_row.columnconfigure(1, weight=3)
        
        # Температура и системная информация
        info_frame = ttk.LabelFrame(second_row, text="🌡️ Системная информация", padding="10")
        info_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(0, 10))
        info_frame.columnconfigure(0, weight=1)
        
        # Температура
        temp_frame = ttk.Frame(info_frame)
        temp_frame.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        
        ttk.Label(temp_frame, text="Температура CPU:").pack(side=tk.LEFT)
        self.temp_label = ttk.Label(temp_frame, text="N/A", style='Value.TLabel')
        self.temp_label.pack(side=tk.RIGHT, padx=(10, 0))
        
        # Прогресс-бар температуры
        self.temp_progress = ttk.Progressbar(info_frame, 
                                           style='CPU.Horizontal.TProgressbar',
                                           length=200, mode='determinate')
        self.temp_progress.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        
        # Системная информация
        sys_info_frame = ttk.Frame(info_frame)
        sys_info_frame.grid(row=2, column=0, sticky=(tk.W, tk.E))
        
        self.sys_info_text = tk.Text(sys_info_frame, height=8, width=30,
                                   font=('Consolas', 9), bg=self.colors['card_bg'],
                                   relief=tk.FLAT, borderwidth=1)
        self.sys_info_text.pack(fill=tk.BOTH, expand=True)
        self.sys_info_text.config(state=tk.DISABLED)
        
        # Список процессов
        processes_frame = ttk.LabelFrame(second_row, text="📋 Диспетчер задач", padding="10")
        processes_frame.grid(row=0, column=1, sticky=(tk.W, tk.E, tk.N, tk.S))
        processes_frame.columnconfigure(0, weight=1)
        processes_frame.rowconfigure(0, weight=1)
        
        # Таблица процессов
        columns = ('pid', 'name', 'cpu', 'memory', 'status')
        self.process_tree = ttk.Treeview(processes_frame, columns=columns, 
                                        show='headings', height=15)
        
        # Настройка колонок
        self.process_tree.heading('pid', text='PID')
        self.process_tree.heading('name', text='Имя процесса')
        self.process_tree.heading('cpu', text='CPU %')
        self.process_tree.heading('memory', text='Память (MB)')
        self.process_tree.heading('status', text='Статус')
        
        self.process_tree.column('pid', width=80, anchor=tk.CENTER)
        self.process_tree.column('name', width=200)
        self.process_tree.column('cpu', width=80, anchor=tk.CENTER)
        self.process_tree.column('memory', width=100, anchor=tk.CENTER)
        self.process_tree.column('status', width=100, anchor=tk.CENTER)
        
        # Полоса прокрутки
        scrollbar = ttk.Scrollbar(processes_frame, orient=tk.VERTICAL, 
                                 command=self.process_tree.yview)
        self.process_tree.configure(yscrollcommand=scrollbar.set)
        
        self.process_tree.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        
        # Кнопки управления процессами
        process_controls = ttk.Frame(processes_frame)
        process_controls.grid(row=1, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=(5, 0))
        
        ttk.Button(process_controls, text="🔄 Обновить", 
                  command=self.refresh_processes).pack(side=tk.LEFT, padx=2)
        ttk.Button(process_controls, text="✖️ Завершить", 
                  command=self.kill_process).pack(side=tk.LEFT, padx=2)
        
        # Графики
        graphs_frame = ttk.Frame(main_container)
        graphs_frame.grid(row=3, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=(0, 10))
        graphs_frame.rowconfigure(0, weight=1)
        graphs_frame.columnconfigure(0, weight=1)
        graphs_frame.columnconfigure(1, weight=1)
        graphs_frame.columnconfigure(2, weight=1)
        
        # Создать графики
        self.setup_charts(graphs_frame)
        
        # Оповещения
        alerts_frame = ttk.LabelFrame(main_container, text="🚨 Оповещения", padding="10")
        alerts_frame.grid(row=4, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=(0, 10))
        alerts_frame.columnconfigure(0, weight=1)
        alerts_frame.rowconfigure(0, weight=1)
        
        self.alerts_text = scrolledtext.ScrolledText(alerts_frame, height=6,
                                                    font=('Segoe UI', 9),
                                                    bg=self.colors['card_bg'],
                                                    relief=tk.FLAT)
        self.alerts_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.alerts_text.insert(tk.END, "Оповещений нет. Система работает нормально.")
        self.alerts_text.config(state=tk.DISABLED)
        
        # Статус бар
        status_frame = ttk.Frame(main_container, relief=tk.SUNKEN, borderwidth=1)
        status_frame.grid(row=5, column=0, sticky=(tk.W, tk.E))
        
        self.status_label = ttk.Label(status_frame, text="Готов к работе...")
        self.status_label.pack(side=tk.LEFT, padx=5)
        
        self.update_time_label = ttk.Label(status_frame, text="")
        self.update_time_label.pack(side=tk.RIGHT, padx=5)
    
    def create_metric_card(self, parent, title, metric_key, color, row, column):
        """Создать карточку с метрикой"""
        card = ttk.LabelFrame(parent, text=title, padding="15")
        card.grid(row=row, column=column, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(0, 10))
        card.columnconfigure(0, weight=1)
        
        # Значение метрики
        value_label = ttk.Label(card, text="0%", style='Value.TLabel', 
                               foreground=color, font=('Segoe UI', 24, 'bold'))
        value_label.grid(row=0, column=0, sticky=tk.W, pady=(0, 10))
        
        # Прогресс-бар
        progress = ttk.Progressbar(card, style=f'{metric_key.split("_")[0].capitalize()}.Horizontal.TProgressbar',
                                 length=200, mode='determinate')
        progress.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        
        # Детали
        details_label = ttk.Label(card, text="Загрузка...", style='Metric.TLabel')
        details_label.grid(row=2, column=0, sticky=tk.W)
        
        # График (упрощенный)
        graph_canvas = tk.Canvas(card, height=50, bg=self.colors['card_bg'], 
                                highlightthickness=0)
        graph_canvas.grid(row=3, column=0, sticky=(tk.W, tk.E), pady=(5, 0))
        
        return {
            'frame': card,
            'value_label': value_label,
            'progress': progress,
            'details_label': details_label,
            'graph_canvas': graph_canvas,
            'metric_key': metric_key,
            'history': []
        }
    
    def setup_charts(self, parent):
        """Создать графики с использованием matplotlib"""
        try:
            import matplotlib
            matplotlib.use('TkAgg')
            
            # График CPU
            cpu_fig = Figure(figsize=(4, 2.5), dpi=80, facecolor=self.colors['card_bg'])
            self.cpu_ax = cpu_fig.add_subplot(111)
            self.cpu_ax.set_facecolor(self.colors['card_bg'])
            self.cpu_line, = self.cpu_ax.plot([], [], color=Config.COLORS['cpu'], linewidth=2)
            self.cpu_ax.set_title('Использование CPU', fontsize=10)
            self.cpu_ax.set_ylim(0, 100)
            self.cpu_ax.set_ylabel('%')
            self.cpu_ax.grid(True, alpha=0.3)
            cpu_fig.tight_layout()
            
            self.cpu_canvas = FigureCanvasTkAgg(cpu_fig, parent)
            self.cpu_canvas.get_tk_widget().grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(0, 5))
            
            # График памяти
            mem_fig = Figure(figsize=(4, 2.5), dpi=80, facecolor=self.colors['card_bg'])
            self.mem_ax = mem_fig.add_subplot(111)
            self.mem_ax.set_facecolor(self.colors['card_bg'])
            self.mem_line, = self.mem_ax.plot([], [], color=Config.COLORS['memory'], linewidth=2)
            self.mem_ax.set_title('Использование памяти', fontsize=10)
            self.mem_ax.set_ylim(0, 100)
            self.mem_ax.set_ylabel('%')
            self.mem_ax.grid(True, alpha=0.3)
            mem_fig.tight_layout()
            
            self.mem_canvas = FigureCanvasTkAgg(mem_fig, parent)
            self.mem_canvas.get_tk_widget().grid(row=0, column=1, sticky=(tk.W, tk.E, tk.N, tk.S), padx=5)
            
            # График диска
            disk_fig = Figure(figsize=(4, 2.5), dpi=80, facecolor=self.colors['card_bg'])
            self.disk_ax = disk_fig.add_subplot(111)
            self.disk_ax.set_facecolor(self.colors['card_bg'])
            self.disk_line, = self.disk_ax.plot([], [], color=Config.COLORS['disk'], linewidth=2)
            self.disk_ax.set_title('Использование диска', fontsize=10)
            self.disk_ax.set_ylim(0, 100)
            self.disk_ax.set_ylabel('%')
            self.disk_ax.grid(True, alpha=0.3)
            disk_fig.tight_layout()
            
            self.disk_canvas = FigureCanvasTkAgg(disk_fig, parent)
            self.disk_canvas.get_tk_widget().grid(row=0, column=2, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(5, 0))
            
            # Инициализировать данные графиков
            self.chart_data = {
                'cpu': deque(maxlen=50),
                'memory': deque(maxlen=50),
                'disk': deque(maxlen=50)
            }
            
        except ImportError:
            # Если matplotlib не установлен, показать сообщение
            ttk.Label(parent, text="Для графиков установите matplotlib: pip install matplotlib",
                     foreground='red', padding=20).grid(row=0, column=0, columnspan=3)
            self.chart_data = None
    
    def update_ui(self):
        """Обновить интерфейс"""
        if not self.running:
            return
        
        try:
            # Получить текущие метрики
            metrics = self.monitor.get_current_metrics()
            
            if not self.paused.get() and metrics:
                # Обновить карточки метрик
                self.update_metric_card(self.cpu_card, 
                                      metrics['cpu_percent'],
                                      metrics.get('system', {}).get('cpu_cores', 1))
                
                self.update_metric_card(self.memory_card,
                                      metrics['memory']['percent'],
                                      metrics['memory'])
                
                self.update_metric_card(self.disk_card,
                                      metrics['disk']['percent'],
                                      metrics['disk'])
                
                # Обновить температуру
                temperature = metrics.get('temperature')
                if temperature:
                    self.temp_label.config(text=f"{temperature:.1f}°C")
                    self.temp_progress['value'] = min(100, temperature)
                else:
                    self.temp_label.config(text="N/A")
                    self.temp_progress['value'] = 0
                
                # Обновить системную информацию
                self.update_system_info(metrics.get('system', {}))
                
                # Обновить список процессов
                self.update_processes(metrics.get('processes', []))
                
                # Обновить графики
                if self.chart_data:
                    self.update_charts(metrics)
                
                # Проверить оповещения
                new_alerts = self.monitor.alert_system.check_metrics(metrics)
                if new_alerts:
                    self.update_alerts()
                
                # Обновить статус бар
                self.update_time_label.config(
                    text=f"Обновлено: {datetime.now().strftime('%H:%M:%S')}"
                )
            
            # Запланировать следующее обновление
            if self.running:
                self.root.after(self.update_interval, self.update_ui)
                
        except Exception as e:
            print(f"Ошибка обновления UI: {e}")
            self.status_label.config(text=f"Ошибка: {e}")
            if self.running:
                self.root.after(self.update_interval, self.update_ui)
    
    def update_metric_card(self, card, percent, details):
        """Обновить карточку метрики"""
        # Обновить значение
        card['value_label'].config(text=f"{percent:.1f}%")
        
        # Обновить прогресс-бар
        card['progress']['value'] = percent
        
        # Обновить детали
        if card['metric_key'] == 'cpu_percent':
            cores = details if isinstance(details, int) else 1
            card['details_label'].config(text=f"{cores} ядер")
        elif card['metric_key'] == 'memory_percent':
            used_gb = details['used'] / (1024**3)
            total_gb = details['total'] / (1024**3)
            card['details_label'].config(
                text=f"{used_gb:.1f} ГБ / {total_gb:.1f} ГБ"
            )
        elif card['metric_key'] == 'disk_percent':
            used_gb = details['used'] / (1024**3)
            total_gb = details['total'] / (1024**3)
            card['details_label'].config(
                text=f"{used_gb:.1f} ГБ / {total_gb:.1f} ГБ"
            )
        
        # Обновить мини-график
        self.update_mini_graph(card, percent)
    
    def update_mini_graph(self, card, value):
        """Обновить мини-график на карточке"""
        canvas = card['graph_canvas']
        history = card['history']
        
        # Добавить новое значение
        history.append(value)
        if len(history) > 30:
            history.pop(0)
        
        # Очистить canvas
        canvas.delete('all')
        
        if len(history) < 2:
            return
        
        # Нарисовать график
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        
        if width <= 1 or height <= 1:
            return
        
        # Масштабировать значения
        max_val = max(history) if history else 100
        min_val = min(history) if history else 0
        if max_val == min_val:
            max_val = min_val + 1
        
        points = []
        for i, val in enumerate(history):
            x = (i / (len(history) - 1)) * (width - 4) + 2
            y = height - 2 - ((val - min_val) / (max_val - min_val)) * (height - 4)
            points.extend([x, y])
        
        # Нарисовать линию
        if len(points) >= 4:
            canvas.create_line(points, fill=Config.COLORS[card['metric_key'].split('_')[0]], 
                             width=2, smooth=True)
    
    def update_system_info(self, system_info):
        """Обновить информацию о системе"""
        self.sys_info_text.config(state=tk.NORMAL)
        self.sys_info_text.delete(1.0, tk.END)
        
        info_text = f"""
Система: {system_info.get('platform', 'Unknown')}
Хост: {system_info.get('hostname', 'Unknown')}
Процессор: {system_info.get('processor', 'Unknown')}
Ядра: {system_info.get('cpu_cores', 1)} логических, {system_info.get('cpu_cores_physical', '?')} физических
Python: {system_info.get('python_version', 'Unknown')}
Время работы: {time.strftime('%H:%M:%S', time.gmtime(time.time() - self.start_time))}
"""
        
        self.sys_info_text.insert(tk.END, info_text.strip())
        self.sys_info_text.config(state=tk.DISABLED)
    
    def update_processes(self, processes):
        """Обновить список процессов"""
        # Очистить текущий список
        for item in self.process_tree.get_children():
            self.process_tree.delete(item)
        
        # Добавить новые процессы
        for i, proc in enumerate(processes):
            tags = ()
            if proc.get('is_system'):
                tags = ('system',)
            
            self.process_tree.insert('', 'end', 
                values=(
                    proc['pid'],
                    proc['name'],
                    f"{min(proc['cpu_percent'], 100):.1f}%",
                    f"{proc['memory_mb']:.1f}",
                    proc['status']
                ),
                tags=tags
            )
        
        # Настроить цвета для системных процессов
        self.process_tree.tag_configure('system', foreground='gray')
    
    def update_charts(self, metrics):
        """Обновить графики"""
        # Добавить данные
        self.chart_data['cpu'].append(metrics['cpu_percent'])
        self.chart_data['memory'].append(metrics['memory']['percent'])
        self.chart_data['disk'].append(metrics['disk']['percent'])
        
        # Обновить график CPU
        if len(self.chart_data['cpu']) > 1:
            self.cpu_line.set_data(range(len(self.chart_data['cpu'])), list(self.chart_data['cpu']))
            self.cpu_ax.set_xlim(0, len(self.chart_data['cpu']) - 1)
            self.cpu_canvas.draw()
        
        # Обновить график памяти
        if len(self.chart_data['memory']) > 1:
            self.mem_line.set_data(range(len(self.chart_data['memory'])), list(self.chart_data['memory']))
            self.mem_ax.set_xlim(0, len(self.chart_data['memory']) - 1)
            self.mem_canvas.draw()
        
        # Обновить график диска
        if len(self.chart_data['disk']) > 1:
            self.disk_line.set_data(range(len(self.chart_data['disk'])), list(self.chart_data['disk']))
            self.disk_ax.set_xlim(0, len(self.chart_data['disk']) - 1)
            self.disk_canvas.draw()
    
    def update_alerts(self):
        """Обновить список оповещений"""
        alerts = self.monitor.alert_system.get_recent_alerts(10)
        
        self.alerts_text.config(state=tk.NORMAL)
        self.alerts_text.delete(1.0, tk.END)
        
        if not alerts:
            self.alerts_text.insert(tk.END, "Оповещений нет. Система работает нормально.")
        else:
            for alert in reversed(alerts):
                try:
                    alert_time = datetime.fromisoformat(alert['timestamp']).strftime("%H:%M:%S")
                except:
                    alert_time = "??:??:??"
                
                # Цветовое кодирование
                color_tag = "warning"
                if alert['type'] in ['cpu', 'temperature']:
                    color_tag = "critical"
                elif alert['value'] > alert['threshold'] * 1.2:
                    color_tag = "critical"
                
                self.alerts_text.insert(tk.END, f"[{alert_time}] {alert['message']}\n", color_tag)
        
        self.alerts_text.config(state=tk.DISABLED)
        
        # Настроить теги для цветов
        self.alerts_text.tag_config("critical", foreground="red")
        self.alerts_text.tag_config("warning", foreground="orange")
    
    def toggle_pause(self):
        """Включить/выключить паузу"""
        self.paused.set(not self.paused.get())
        if self.paused.get():
            self.status_label.config(text="Пауза")
        else:
            self.status_label.config(text="Мониторинг активен")
    
    def open_settings(self):
        """Открыть окно настроек"""
        settings_window = tk.Toplevel(self.root)
        settings_window.title("Настройки")
        settings_window.geometry("400x400")
        settings_window.transient(self.root)
        settings_window.grab_set()
        
        # Вкладки
        notebook = ttk.Notebook(settings_window)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Вкладка порогов
        thresholds_frame = ttk.Frame(notebook)
        notebook.add(thresholds_frame, text="Пороги оповещений")
        
        ttk.Label(thresholds_frame, text="Установите пороговые значения:").pack(pady=10)
        
        thresholds = {}
        for i, (key, value) in enumerate(Config.ALERT_THRESHOLDS.items()):
            frame = ttk.Frame(thresholds_frame)
            frame.pack(fill=tk.X, padx=20, pady=5)
            
            label_text = {
                'cpu_percent': 'CPU (%)',
                'memory_percent': 'Память (%)',
                'disk_percent': 'Диск (%)',
                'temperature': 'Температура (°C)'
            }.get(key, key)
            
            ttk.Label(frame, text=label_text, width=20).pack(side=tk.LEFT)
            
            var = tk.DoubleVar(value=value)
            thresholds[key] = var
            
            spinbox = ttk.Spinbox(frame, from_=0, to=100 if key != 'temperature' else 120, 
                                 textvariable=var, width=10)
            spinbox.pack(side=tk.RIGHT)
        
        # Вкладка общих настроек
        general_frame = ttk.Frame(notebook)
        notebook.add(general_frame, text="Общие настройки")
        
        ttk.Label(general_frame, text="Интервал обновления (сек):").pack(pady=10)
        
        interval_var = tk.DoubleVar(value=Config.UPDATE_INTERVAL)
        interval_spin = ttk.Spinbox(general_frame, from_=0.5, to=10, 
                                   textvariable=interval_var, width=10)
        interval_spin.pack()
        
        # Кнопки
        button_frame = ttk.Frame(settings_window)
        button_frame.pack(fill=tk.X, padx=10, pady=10)
        
        def save_settings():
            # Сохранить пороги
            for key, var in thresholds.items():
                Config.ALERT_THRESHOLDS[key] = var.get()
            
            # Сохранить интервал
            Config.UPDATE_INTERVAL = interval_var.get()
            self.update_interval = int(Config.UPDATE_INTERVAL * 1000)
            
            # Сохранить в файл
            Config.save_config()
            
            messagebox.showinfo("Настройки", "Настройки сохранены!")
            settings_window.destroy()
        
        ttk.Button(button_frame, text="Сохранить", command=save_settings).pack(side=tk.RIGHT, padx=5)
        ttk.Button(button_frame, text="Отмена", command=settings_window.destroy).pack(side=tk.RIGHT, padx=5)
    
    def export_data(self):
        """Экспортировать данные в CSV"""
        try:
            export_file = Config.DATA_DIR / f"export-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
            self.monitor.history.save_to_csv(export_file)
            messagebox.showinfo("Экспорт", f"Данные экспортированы в:\n{export_file}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось экспортировать данные:\n{e}")
    
    def refresh_processes(self):
        """Обновить список процессов"""
        # Метрики уже обновляются автоматически
        self.status_label.config(text="Список процессов обновлен")
    
    def kill_process(self):
        """Завершить выбранный процесс"""
        selection = self.process_tree.selection()
        if not selection:
            messagebox.showwarning("Завершение процесса", "Выберите процесс из списка")
            return
        
        item = self.process_tree.item(selection[0])
        pid = item['values'][0]
        name = item['values'][1]
        
        if messagebox.askyesno("Завершение процесса", 
                             f"Завершить процесс {name} (PID: {pid})?"):
            try:
                if platform.system() == "Windows":
                    os.system(f"taskkill /F /PID {pid}")
                else:
                    os.kill(pid, signal.SIGTERM)
                messagebox.showinfo("Завершение процесса", f"Процесс {name} завершен")
            except Exception as e:
                messagebox.showerror("Ошибка", f"Не удалось завершить процесс:\n{e}")
    
    def quit_app(self):
        """Завершить приложение"""
        self.running = False
        self.monitor.stop()
        self.root.quit()
        self.root.destroy()
    
    def run(self):
        """Запустить графический интерфейс"""
        self.start_time = time.time()
        self.root.mainloop()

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
        self.gui = None
        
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
                
                # Добавить в историю
                self.history.add_metrics(metrics)
                
                # Отправить в очередь для GUI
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
        """Получить текущие метрики"""
        return self.current_metrics if self.current_metrics else self.metrics_collector.get_all_metrics()
    
    def run_gui(self):
        """Запустить в GUI режиме"""
        print("=" * 60)
        print("🖥️  RESOURCE MONITOR v2.0 - GUI Version")
        print("=" * 60)
        print("Starting GUI application...")
        
        self.running = True
        self.collector_thread = threading.Thread(target=self.collect_metrics, daemon=True)
        self.collector_thread.start()
        
        # Создать и запустить GUI
        self.gui = ResourceMonitorGUI(self)
        self.gui.run()
        
        self.stop()
    
    def stop(self):
        """Остановить монитор"""
        self.running = False
        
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
  %(prog)s                  # Запустить GUI приложение
  %(prog)s --interval 2.0   # Обновление каждые 2 секунды
        '''
    )
    
    parser.add_argument('--interval', type=float, default=1.0,
                       help='Интервал обновления метрик в секундах (по умолчанию: 1.0)')
    
    args = parser.parse_args()
    
    # Обновить конфигурацию из аргументов командной строки
    Config.UPDATE_INTERVAL = args.interval
    
    # Создать и запустить монитор
    monitor = ResourceMonitor()
    
    try:
        monitor.run_gui()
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