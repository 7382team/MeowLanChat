import socket
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, Menu
import sys
import json
import os
import ctypes
import wave
import datetime
import shutil
import uuid

# --- 嘗試導入 SoundDevice ---
try:
    import sounddevice as sd
    VOICE_LIB = "sounddevice"
    VOICE_ENABLED = True
    VOICE_STATUS = "ON (SD)"
except ImportError:
    VOICE_LIB = None
    VOICE_ENABLED = False
    VOICE_STATUS = "OFF (No Lib)"
    print("請執行: pip install sounddevice numpy")

# --- Windows Flash API ---
class FLASHWINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('hwnd', ctypes.c_void_p), ('dwFlags', ctypes.c_uint), ('uCount', ctypes.c_uint), ('dwTimeout', ctypes.c_uint)]

def flash_window(root):
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if hwnd == 0: hwnd = root.winfo_id()
        finfo = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x00000003 | 0x0000000C, 0, 0)
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(finfo))
    except: pass

# --- 1. 全域設定 ---
def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        IP = s.getsockname()[0]
        s.close()
        return IP
    except:
        return '127.0.0.1'

MY_IP = get_local_ip()
USERNAME = f"User-{MY_IP.split('.')[-1]}" 
MY_UID = str(uuid.uuid4())

CHANNEL_ID = "MEOW_FAMILY_CRUISE_2025" 

DISCOVERY_PORT = 50000      
MESSAGE_PORT = 50001        
FILE_PORT = 50003 

CHUNK = 1024                
CHANNELS = 1                
RATE = 48000 
MAX_RECORD_SECONDS = 15 

online_users = {}
my_friends = set()           
friends_who_added_me = set() 
chat_history = {}
unread_ips = set()

selected_input_device = None
selected_output_device = None

is_recording = False
recorded_frames = []

CONFIG_FILE = "config.json"
HISTORY_FILE = "history.json"
VOICE_DIR = "voice_messages"

if not os.path.exists(VOICE_DIR):
    os.makedirs(VOICE_DIR)

# --- 自動清理 ---
def cleanup_old_files(days_to_keep=3):
    now = time.time()
    cutoff = now - (days_to_keep * 86400)
    for filename in os.listdir(VOICE_DIR):
        if filename.endswith(".wav"):
            file_path = os.path.join(VOICE_DIR, filename)
            try:
                if os.path.getmtime(file_path) < cutoff: os.remove(file_path)
            except: pass

# --- 儲存讀取 ---
DEFAULT_SEARCH_INTERVAL = 15 

def load_config():
    global USERNAME, my_friends, MY_UID
    settings = {'search_interval': DEFAULT_SEARCH_INTERVAL}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                USERNAME = data.get("name", USERNAME)
                my_friends.update(data.get("friends", []))
                MY_UID = data.get("uuid", MY_UID)
                settings['search_interval'] = data.get('search_interval', DEFAULT_SEARCH_INTERVAL)
        except: pass
    return settings

def save_config(interval=None):
    try:
        data = {"name": USERNAME, "friends": list(my_friends), "uuid": MY_UID}
        if interval is not None:
            data['search_interval'] = interval
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except: pass

def load_history():
    global chat_history
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f: chat_history = json.load(f)
        except: pass

def save_history_message(ip, message):
    if ip not in chat_history: chat_history[ip] = []
    chat_history[ip].append(message)
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f: json.dump(chat_history, f, ensure_ascii=False, indent=4)
    except: pass

# --- 2. 網路探索 ---
class DiscoveryManager:
    def __init__(self, gui):
        self.gui = gui
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try: self.sock.bind(('', DISCOVERY_PORT))
        except: pass
        threading.Thread(target=self._listen, daemon=True).start()

    def send_broadcast(self):
        msg = f"{CHANNEL_ID}:DISCOVERY_REQUEST:{USERNAME}:{MY_UID}"
        try: 
            self.sock.sendto(msg.encode('utf-8'), ('255.255.255.255', DISCOVERY_PORT))
            time.sleep(0.05)
            self.sock.sendto(msg.encode('utf-8'), ('255.255.255.255', DISCOVERY_PORT))
        except: pass

    def send_offline_signal(self):
        try: self.sock.sendto(f"{CHANNEL_ID}:STATUS:OFFLINE".encode('utf-8'), ('255.255.255.255', MESSAGE_PORT))
        except: pass

    def _listen(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(1024)
                msg = data.decode('utf-8', errors='ignore')
                sender_ip = addr[0]

                if not msg.startswith(CHANNEL_ID + ":"): continue
                clean_msg = msg[len(CHANNEL_ID)+1:] 
                parts = clean_msg.split(":")

                if len(parts) >= 3:
                    sender_uid = parts[2]
                    if sender_uid == MY_UID: continue
                elif sender_ip == MY_IP:
                    continue

                if clean_msg.startswith("DISCOVERY_REQUEST:"):
                    name = parts[1]
                    online_users[sender_ip] = (name, time.time())
                    
                    resp = f"{CHANNEL_ID}:DISCOVERY_RESPONSE:{USERNAME}:{MY_UID}"
                    self.sock.sendto(resp.encode('utf-8'), (sender_ip, DISCOVERY_PORT))
                    
                    if sender_ip in my_friends:
                        self.gui.send_direct_message(sender_ip, "STATUS:I_ADDED_YOU")

                elif clean_msg.startswith("DISCOVERY_RESPONSE:"):
                    name = parts[1]
                    online_users[sender_ip] = (name, time.time())
                    self.gui.root.after(0, self.gui.update_user_list_trigger)
                    if sender_ip in my_friends:
                        self.gui.send_direct_message(sender_ip, "STATUS:I_ADDED_YOU")
            except: time.sleep(1)

# --- 3. 語音訊息處理 ---
class VoiceMessageManager:
    def __init__(self, gui):
        self.gui = gui
        self.tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.tcp_sock.bind(('', FILE_PORT))
            self.tcp_sock.listen(5)
            threading.Thread(target=self._tcp_listener, daemon=True).start()
        except OSError as e:
            print(f"TCP Bind Error: {e}")

    def get_device_list(self):
        if not VOICE_ENABLED: return [], []
        try:
            devices = sd.query_devices()
            inputs, outputs = [], []
            for i, dev in enumerate(devices):
                name = dev['name']
                try: name = name.encode('cp1252').decode('utf-8') 
                except: pass
                if dev['max_input_channels'] > 0: inputs.append((i, name))
                if dev['max_output_channels'] > 0: outputs.append((i, name))
            return inputs, outputs
        except: return [], []

    def start_recording(self):
        global is_recording, recorded_frames
        if not VOICE_ENABLED: return False
        is_recording = True; recorded_frames = []
        threading.Thread(target=self._record_loop, daemon=True).start()
        return True

    def _record_loop(self):
        global is_recording, recorded_frames
        start_time = time.time()
        try:
            with sd.RawInputStream(samplerate=RATE, blocksize=CHUNK, device=selected_input_device, dtype='int16', channels=CHANNELS) as stream:
                while is_recording:
                    elapsed = time.time() - start_time
                    self.gui.root.after(0, lambda t=elapsed: self.gui.update_recording_status(t))
                    if elapsed > MAX_RECORD_SECONDS: break 
                    data, overflow = stream.read(CHUNK)
                    recorded_frames.append(data)
        except Exception as e: print(f"Record Error: {e}")
        
        if is_recording:
            self.gui.root.after(0, self.gui.stop_recording_action)

    def stop_recording_and_save(self):
        global is_recording, recorded_frames
        is_recording = False
        if not recorded_frames: return None

        filename = f"voice_sent_{int(time.time())}.wav"
        filepath = os.path.join(VOICE_DIR, filename)
        try:
            wf = wave.open(filepath, 'wb')
            wf.setnchannels(CHANNELS); wf.setsampwidth(2); wf.setframerate(RATE)
            wf.writeframes(b''.join(recorded_frames)); wf.close()
            return filepath
        except Exception as e: return None

    def play_audio(self, filepath):
        if not os.path.exists(filepath): return messagebox.showerror("Error", "Audio file not found.")
        threading.Thread(target=self._play_thread, args=(filepath,), daemon=True).start()

    def _play_thread(self, filepath):
        try:
            wf = wave.open(filepath, 'rb')
            data = wf.readframes(CHUNK)
            stream = sd.RawOutputStream(samplerate=wf.getframerate(), blocksize=CHUNK, device=selected_output_device, dtype='int16', channels=wf.getnchannels())
            stream.start()
            while data: stream.write(data); data = wf.readframes(CHUNK)
            stream.stop(); stream.close(); wf.close()
        except Exception as e: print(f"Play Error: {e}")

    def send_file(self, target_ip, filepath, is_group=False):
        threading.Thread(target=self._send_file_thread, args=(target_ip, filepath, is_group), daemon=True).start()

    def _send_file_thread(self, target_ip, filepath, is_group):
        try:
            filesize = os.path.getsize(filepath)
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(3); s.connect((target_ip, FILE_PORT))
            filename = os.path.basename(filepath)
            if is_group: filename = "GROUP_" + filename
            s.send(f"{filesize}|{filename}".encode('utf-8') + b'\n')
            with open(filepath, 'rb') as f:
                while True:
                    bytes_read = f.read(4096)
                    if not bytes_read: break
                    s.sendall(bytes_read)
            s.close()
        except: pass

    def _tcp_listener(self):
        while True:
            try:
                conn, addr = self.tcp_sock.accept()
                sender_ip = addr[0]
                buffer = b""
                while b'\n' not in buffer: buffer += conn.recv(1)
                header_str = buffer.decode('utf-8').strip()
                filesize, original_name = header_str.split('|')
                filesize = int(filesize)
                save_path = os.path.join(VOICE_DIR, f"voice_recv_{int(time.time())}_{sender_ip}.wav")
                received = 0
                with open(save_path, 'wb') as f:
                    while received < filesize:
                        data = conn.recv(4096); received += len(data)
                        if not data: break
                        f.write(data)
                conn.close()
                self.gui.root.after(0, lambda: self.gui.on_voice_received(sender_ip, save_path, original_name))
            except: pass

class VoiceChatGUI:
    def __init__(self):
        settings = load_config()
        load_history()
        cleanup_old_files(days_to_keep=3)
        
        self.search_interval = settings.get('search_interval', DEFAULT_SEARCH_INTERVAL)
        self._loop_id = None 

        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('meow.lanchat.app.v20.5') 
        except: pass

        self.root = tk.Tk()
        self.root.title(f"MeowLanChat (v20.5 Syntax Fix)")
        self.root.geometry("650x900") 

        try:
            if os.path.exists("meow.ico"): self.root.iconbitmap("meow.ico")
        except: pass

        # Top
        top = tk.Frame(self.root); top.pack(side=tk.TOP, fill=tk.X)
        tf = tk.Frame(top); tf.pack(fill=tk.X, pady=5)
        self.name_lbl = tk.Label(tf, text=f"My Name: {USERNAME} ({MY_IP})", font=("Arial", 12, "bold"), fg="blue")
        self.name_lbl.pack(side=tk.LEFT, padx=10)
        
        btn_area = tk.Frame(tf); btn_area.pack(side=tk.RIGHT, padx=10)
        
        tk.Button(btn_area, text="Refresh Users", command=self.manual_refresh_action).pack(side=tk.RIGHT, padx=5)
        tk.Button(btn_area, text="Settings", command=self.show_settings_dialog).pack(side=tk.RIGHT, padx=5) 
        tk.Button(btn_area, text="Edit Name", command=self.edit_name).pack(side=tk.RIGHT)

        tk.Label(top, text="(Right-click to Connect/Disconnect)", fg="gray").pack()

        # List
        self.tree = ttk.Treeview(top, columns=("ip", "name", "status", "notify"), show="headings", height=6)
        self.tree.heading("ip", text="IP"); self.tree.heading("name", text="Name"); self.tree.heading("status", text="Status"); self.tree.heading("notify", text="Alerts")
        self.tree.column("ip", width=120); self.tree.column("name", width=150); self.tree.column("status", width=100); self.tree.column("notify", width=100)
        self.tree.tag_configure('connected', foreground='green'); self.tree.tag_configure('pending', foreground='#FF8C00'); self.tree.tag_configure('gray', foreground='gray'); self.tree.tag_configure('unread', foreground='red', font=("Arial", 9, "bold"))
        self.tree.pack(fill=tk.X, padx=10)
        self.tree.bind("<<TreeviewSelect>>", self.on_click); self.tree.bind("<Button-3>", self.show_menu)
        self.menu = Menu(self.root, tearoff=0)

        # Record Btn
        rf = tk.Frame(self.root, pady=10); rf.pack(side=tk.TOP, fill=tk.X)
        self.btn_record = tk.Button(rf, text="Hold to Record (Max 15s)", bg="#dddddd", font=("Arial", 12, "bold"), height=2)
        self.btn_record.pack(fill=tk.X, padx=50)
        self.btn_record.bind("<ButtonPress-1>", self.start_recording_action); self.btn_record.bind("<ButtonRelease-1>", self.stop_recording_action)

        self.lbl_chat_target = tk.Label(self.root, text="Chatting with: 📢 Broadcast (Connected)", font=("Arial", 10, "bold"), bg="#eee")
        self.lbl_chat_target.pack(fill=tk.X, padx=10, pady=2)

        btm = tk.Frame(self.root); btm.pack(side=tk.BOTTOM, fill=tk.X)
        self.lbl_status = tk.Label(btm, text="Idle", bd=1, relief=tk.SUNKEN, anchor="w"); self.lbl_status.pack(side=tk.BOTTOM, fill=tk.X)

        af = tk.LabelFrame(btm, text="Audio Settings", padx=5, pady=5); af.pack(side=tk.BOTTOM, fill=tk.X, padx=5, pady=5)
        tk.Label(af, text="Mic:").pack(side=tk.LEFT); self.cb_mic = ttk.Combobox(af, state="readonly", width=25); self.cb_mic.pack(side=tk.LEFT, padx=5)
        self.cb_mic.bind("<<ComboboxSelected>>", self.on_mic_change)
        tk.Label(af, text="Spk:").pack(side=tk.LEFT); self.cb_spk = ttk.Combobox(af, state="readonly", width=25); self.cb_spk.pack(side=tk.LEFT, padx=5)
        self.cb_spk.bind("<<ComboboxSelected>>", self.on_spk_change)
        tk.Button(af, text="Refresh", command=self.load_audio_list).pack(side=tk.RIGHT)

        inp = tk.Frame(btm, bg="#e0e0e0", bd=1, relief=tk.RAISED); inp.pack(side=tk.BOTTOM, fill=tk.X)
        inn = tk.Frame(inp, bg="#e0e0e0", padx=10, pady=10); inn.pack(fill=tk.X)
        self.entry = tk.Entry(inn, font=("Arial", 12)); self.entry.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.entry.bind("<Return>", self.send_msg)
        tk.Button(inn, text="Send", command=self.send_msg, bg="#2196F3", fg="white").pack(side=tk.RIGHT, padx=5)

        self.nb = ttk.Notebook(self.root); self.nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10)
        self.chat_tabs = {}

        self.disco = DiscoveryManager(self); self.voice_mgr = VoiceMessageManager(self)
        
        self.load_audio_list()
        self.create_chat_tab("GROUP", "📢 Broadcast (Connected)")
        
        threading.Thread(target=self.msg_listener, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        # 啟動時，延遲1秒執行第一次廣播
        self.root.after(1000, lambda: self.update_loop(restart_timer=True))

    def manual_refresh_action(self):
        global online_users
        for ip in list(online_users.keys()):
            if ip not in unread_ips:
                del online_users[ip]
        self._refresh_ui()
        def _burst_scan():
            for _ in range(3):
                self.disco.send_broadcast()
                time.sleep(0.1)
        threading.Thread(target=_burst_scan, daemon=True).start()

    def show_settings_dialog(self):
        settings_win = tk.Toplevel(self.root)
        settings_win.title("Settings")
        settings_win.geometry("350x250")
        settings_win.transient(self.root) 

        tk.Label(settings_win, text="Auto Search Interval (seconds):", anchor="w", font=("Arial", 10, "bold")).pack(fill="x", padx=10, pady=(10, 5))
        
        current_interval = self.search_interval
        interval_var = tk.StringVar(settings_win, value=str(current_interval))
        interval_entry = tk.Entry(settings_win, textvariable=interval_var)
        interval_entry.pack(fill="x", padx=10)
        
        tk.Label(settings_win, text=f"(Note: Timeout threshold is {current_interval + 5}s)", fg="gray", anchor="w").pack(fill="x", padx=10)
        
        tk.Label(settings_win, text="Data Management:", anchor="w", font=("Arial", 10, "bold")).pack(fill="x", padx=10, pady=(20, 5))
        
        tk.Button(settings_win, text="Delete All History", bg="#ffcccc", fg="red", 
                  command=lambda: self.clear_all_history(parent_win=settings_win)).pack(fill="x", padx=20)

        def save_action():
            try:
                new_interval = int(interval_var.get())
                if new_interval < 2:
                    messagebox.showerror("Error", "Interval must be at least 2 seconds.", parent=settings_win)
                    return
                
                self.search_interval = new_interval
                save_config(interval=new_interval)
                
                self.update_loop(restart_timer=True)
                settings_win.destroy()
            except ValueError:
                messagebox.showerror("Error", "Please enter a valid number.", parent=settings_win)

        tk.Frame(settings_win).pack(pady=10) 
        tk.Button(settings_win, text="Save & Apply", command=save_action, bg="#ddddff").pack(pady=10, fill='x', padx=20)

    def update_loop(self, restart_timer=False):
        
        if restart_timer and hasattr(self, '_loop_id') and self._loop_id is not None:
            self.root.after_cancel(self._loop_id)

        self.disco.send_broadcast()
        self._refresh_ui()
        
        interval_ms = int(self.search_interval * 1000)
        self._loop_id = self.root.after(interval_ms, self.update_loop)

    def create_chat_tab(self, ip, name):
        if ip in self.chat_tabs: return self.chat_tabs[ip]
        frame = tk.Frame(self.nb)
        text_box = tk.Text(frame, state="disabled", font=("Arial", 10))
        text_box.pack(fill="both", expand=True)
        self.nb.add(frame, text=name)
        self.chat_tabs[ip] = {'frame': frame, 'text': text_box}
        
        target = "GROUP" if ip == "GROUP" else ip
        if target in chat_history:
            text_box.config(state="normal")
            for r in chat_history[target]: self._insert_history_line(text_box, r)
            text_box.config(state="disabled")
        return self.chat_tabs[ip]

    def _insert_history_line(self, t, raw_msg):
        if raw_msg.startswith("VOICE|"):
            parts = raw_msg.split("|", 2)
            if len(parts) >= 3:
                path, d = parts[1], parts[2]
                if os.path.exists(path):
                    s = t.index("end-1c"); t.insert("end", d+"\n"); e = t.index("end-1c")
                    tg = f"vh_{hash(path)}_{int(time.time())}"
                    t.tag_add(tg, s, e); t.tag_config(tg, foreground="blue", underline=1)
                    t.tag_bind(tg, "<Button-1>", lambda ev, pa=path: self.voice_mgr.play_audio(pa))
                    t.tag_bind(tg, "<Enter>", lambda ev: t.config(cursor="hand2")); t.tag_bind(tg, "<Leave>", lambda e: t.config(cursor=""))
                else: t.insert("end", d + " (File Missing)\n")
        elif raw_msg.startswith("TEXT|"): t.insert("end", raw_msg[5:]+"\n")
        else: t.insert("end", raw_msg+"\n")

    def switch_tab(self, ip, name, do_select=True):
        if ip not in self.chat_tabs: self.create_chat_tab(ip, name)
        if do_select:
            self.nb.select(self.chat_tabs[ip]['frame'])
        return self.chat_tabs[ip]

    # ★★★ 修正：正確的 try...except 縮排 ★★★
    def clear_all_history(self, parent_win=None):
        target_win = parent_win if parent_win else self.root
        if not messagebox.askyesno("Confirm", "Delete ALL history?", parent=target_win): return
        
        sd.stop()
        global chat_history; chat_history.clear()
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump({}, f)
        except:
            pass
            
        for f in os.listdir(VOICE_DIR):
            try: os.unlink(os.path.join(VOICE_DIR, f))
            except: pass
        for ip, data in self.chat_tabs.items():
            t = data['text']; t.config(state="normal"); t.delete("1.0", "end"); t.config(state="disabled")
        messagebox.showinfo("Success", "All history cleared.", parent=target_win)

    def start_recording_action(self, event):
        current_tab = self.nb.select()
        target_ip = None
        for ip, data in self.chat_tabs.items():
            if data['frame']._w == current_tab: target_ip = ip; break
        
        if not target_ip:
            sel = self.tree.selection()
            if sel: target_ip = self.tree.item(sel[0], "values")[0]
            else: target_ip = "GROUP"
        
        if target_ip != "GROUP":
            if not ((target_ip in my_friends) and (target_ip in friends_who_added_me)):
                self.lbl_status.config(text="Not connected!")
                return
        if self.voice_mgr.start_recording():
            self.btn_record.config(bg="#ffcccc", text="Recording... (0s)")
            self.lbl_status.config(text="Recording...")

    def update_recording_status(self, seconds):
        if is_recording: self.btn_record.config(text=f"Recording... ({int(seconds)}s / {MAX_RECORD_SECONDS}s)")

    def stop_recording_action(self, event=None):
        if not is_recording: return
        self.btn_record.config(bg="#dddddd", text="Hold to Record (Max 15s)")
        self.lbl_status.config(text="Sending voice message...")
        filepath = self.voice_mgr.stop_recording_and_save()
        
        current_tab = self.nb.select()
        target_ip = None
        for ip, data in self.chat_tabs.items():
            if data['frame']._w == current_tab: target_ip = ip; break
        if not target_ip: target_ip = "GROUP"

        if filepath and target_ip:
            dur = f"{os.path.getsize(filepath) // 30000}s"
            display_txt = f"[🔊 Voice Message {dur}]"
            if target_ip == "GROUP":
                count = 0
                for friend_ip in list(online_users.keys()):
                    if (friend_ip in my_friends) and (friend_ip in friends_who_added_me):
                        self.voice_mgr.send_file(friend_ip, filepath, is_group=True); count += 1
                self.add_log("Me", display_txt, "GROUP", True)
                self.lbl_status.config(text=f"Voice broadcast to {count} users.")
            else:
                self.voice_mgr.send_file(target_ip, filepath, is_group=False)
                self.add_log("Me", display_txt, target_ip, True)
                self.lbl_status.config(text="Voice message sent.")
        else: self.lbl_status.config(text="Recording failed/short.")

    def on_voice_received(self, sender_ip, filepath, original_name):
        if sender_ip not in online_users: online_users[sender_ip] = (sender_ip, time.time()); self.update_user_list_trigger()
        else: online_users[sender_ip] = (online_users[sender_ip][0], time.time())
        self.update_user_list_trigger()
        
        name = online_users[sender_ip][0]
        dur = f"{os.path.getsize(filepath) // 30000}s"
        if self.root.focus_displayof() is None: flash_window(self.root)
        msg_display = f"[🔊 Voice Message {dur}]"
        
        if original_name.startswith("GROUP_"):
            self.add_log(name, msg_display, "GROUP", save=True, is_voice=True, filepath=filepath, switch=False)
            current_tab = self.nb.select(); group_frame = self.chat_tabs.get("GROUP", {}).get('frame')
            if not (group_frame and group_frame._w == current_tab): unread_ips.add("GROUP"); self.update_user_list_trigger()
        else:
            self.add_log(name, msg_display, sender_ip, save=True, is_voice=True, filepath=filepath, switch=False)
            current_tab = self.nb.select(); chat_frame = self.chat_tabs.get(sender_ip, {}).get('frame')
            if not (chat_frame and chat_frame._w == current_tab): unread_ips.add(sender_ip); self.update_user_list_trigger()

    def load_audio_list(self):
        global selected_input_device, selected_output_device
        inputs, outputs = self.voice_mgr.get_device_list()
        self.imap = {f"{i}: {n}": i for i, n in inputs}
        self.omap = {f"{i}: {n}": i for i, n in outputs}
        m_vals = ["Default"] + list(self.imap.keys()); s_vals = ["Default"] + list(self.omap.keys())
        self.cb_mic['values'] = m_vals; self.cb_spk['values'] = s_vals
        if m_vals: self.cb_mic.current(0); selected_input_device = self.imap.get(m_vals[0], None)
        if s_vals: self.cb_spk.current(0); selected_output_device = self.omap.get(s_vals[0], None)

    def on_mic_change(self, e):
        global selected_input_device
        v = self.cb_mic.get()
        selected_input_device = self.imap.get(v) if v != "Default" else None

    def on_spk_change(self, e):
        global selected_output_device
        v = self.cb_spk.get()
        selected_output_device = self.omap.get(v) if v != "Default" else None

    def update_user_list_trigger(self): self._refresh_ui()

    def _refresh_ui(self):
        try:
            sel = self.tree.selection()
            saved_ip = self.tree.item(sel[0], "values")[0] if sel else None
            for i in self.tree.get_children(): self.tree.delete(i)
            
            g_notify = ""; g_tag = "connected"
            if "GROUP" in unread_ips: g_notify = "🔴 NEW!"; g_tag = "unread"
            g_item = self.tree.insert("", "end", values=("GROUP", "📢 Broadcast (Connected)", "Broadcast", g_notify), tags=(g_tag,))
            if saved_ip == "GROUP": self.tree.selection_set(g_item); self.tree.focus(g_item)

            now = time.time()
            timeout_threshold = self.search_interval + 5
            for ip in list(online_users.keys()):
                if now - online_users[ip][1] > timeout_threshold:
                    if ip not in unread_ips:
                        del online_users[ip]
                        if ip in self.chat_tabs:
                             self.nb.forget(self.chat_tabs[ip]['frame'])
                             del self.chat_tabs[ip]

            for ip, (name, t) in list(online_users.items()):
                i_add = ip in my_friends; he_add = ip in friends_who_added_me
                status, tag = "Stranger", "gray"
                if i_add and he_add: status="Connected"; tag="connected"
                elif i_add: status="Waiting..."; tag="pending"
                elif he_add: status="Invited You"; tag="gray"
                
                notify = ""
                if ip in unread_ips: notify = "🔴 NEW!"; tag = "unread"; status = "New Message!"
                
                item = self.tree.insert("", "end", values=(ip, name, status, notify), tags=(tag,))
                if ip == saved_ip: self.tree.selection_set(item); self.tree.focus(item)
            self.chk_btns()
        except: pass

    def chk_btns(self):
        sel = self.tree.selection()
        current_tab = self.nb.select()
        if "GROUP" in self.chat_tabs and self.chat_tabs["GROUP"]['frame']._w == current_tab:
             self.btn_record.config(state=tk.NORMAL if VOICE_ENABLED else tk.DISABLED)
             self.lbl_chat_target.config(text="Chatting with: 📢 Broadcast (Connected)")
             return
        if not sel: 
            self.btn_record.config(state=tk.DISABLED); return
        ip = self.tree.item(sel[0], "values")[0]
        if ip == "GROUP":
            self.btn_record.config(state=tk.NORMAL if VOICE_ENABLED else tk.DISABLED)
            self.lbl_chat_target.config(text="Chatting with: 📢 Broadcast (Connected)")
            return
        name = self.tree.item(sel[0], "values")[1]
        is_mutual = (ip in my_friends) and (ip in friends_who_added_me)
        self.btn_record.config(state=tk.NORMAL if is_mutual and VOICE_ENABLED else tk.DISABLED)
        self.lbl_chat_target.config(text=f"Chatting with: {name} ({ip})")

    def on_click(self, e):
        self.chk_btns()
        sel = self.tree.selection()
        if sel:
            ip = self.tree.item(sel[0], "values")[0]
            name = self.tree.item(sel[0], "values")[1]
            if ip in unread_ips: 
                unread_ips.remove(ip); self._refresh_ui()
            self.switch_tab(ip, name, do_select=True)

    def show_menu(self, e):
        row = self.tree.identify_row(e.y)
        if row:
            self.tree.selection_set(row)
            ip = self.tree.item(row, "values")[0]
            if ip == "GROUP": return
            self.menu.delete(0, tk.END)
            if ip in my_friends: self.menu.add_command(label="Disconnect", command=lambda: self.set_pair(ip, False))
            else: self.menu.add_command(label="Connect", command=lambda: self.set_pair(ip, True))
            self.menu.post(e.x_root, e.y_root)

    def set_pair(self, ip, add):
        if add:
            my_friends.add(ip)
            self.send_direct_message(ip, "STATUS:I_ADDED_YOU")
            self.add_log("System", f"Sent connect request to {ip}", ip, True)
        else:
            if ip in my_friends: my_friends.remove(ip)
            self.send_direct_message(ip, "STATUS:I_REMOVED_YOU")
            self.add_log("System", f"Disconnected from {ip}", ip, True)
        save_config()
        self._refresh_ui()

    def edit_name(self):
        global USERNAME
        val = simpledialog.askstring("Name", "Enter name:", initialvalue=USERNAME, parent=self.root)
        if val:
            USERNAME = val.strip()
            self.name_lbl.config(text=f"My Name: {USERNAME} ({MY_IP})")
            save_config()
            self.disco.send_broadcast()

    def send_direct_message(self, ip, msg):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        secure_msg = f"{CHANNEL_ID}:{msg}"
        try: sock.sendto(secure_msg.encode('utf-8'), (ip, MESSAGE_PORT))
        except: pass
        finally: sock.close()

    def send_msg(self, e=None):
        txt = self.entry.get().strip()
        if not txt: return
        current_tab = self.nb.select()
        target_ip = None
        if "GROUP" in self.chat_tabs and self.chat_tabs["GROUP"]['frame']._w == current_tab: target_ip = "GROUP"
        else:
            sel = self.tree.selection()
            if sel: target_ip = self.tree.item(sel[0], "values")[0]
        if not target_ip: return messagebox.showwarning("Err", "Select user", parent=self.root)

        if target_ip == "GROUP":
            for friend_ip in list(online_users.keys()):
                if (friend_ip in my_friends) and (friend_ip in friends_who_added_me):
                    self.send_direct_message(friend_ip, f"GROUPMSG:{USERNAME}:{txt}")
            self.add_log("Me", txt, "GROUP", True)
        else:
            if not ((target_ip in my_friends) and (target_ip in friends_who_added_me)):
                return messagebox.showerror("Err", "Not Connected!", parent=self.root)
            self.send_direct_message(target_ip, f"MSG:{USERNAME}:{txt}")
            self.add_log("Me", txt, target_ip, True)
        self.entry.delete(0, "end")

    # ★ 修正：新增 switch 參數
    def add_log(self, sender, txt, ip, save=False, is_voice=False, filepath=None, switch=False):
        if not ip: return
        tab_name = "📢 Broadcast (Connected)" if ip == "GROUP" else online_users.get(ip, (ip,))[0]
        
        # 傳入 switch
        tab = self.switch_tab(ip, tab_name, do_select=switch)
        
        t = tab['text']
        t.config(state="normal")
        if is_voice and filepath:
            start = t.index("end-1c"); t.insert("end", f"[{time.strftime('%H:%M')}] {sender}: {txt}\n"); end = t.index("end-1c")
            tag = f"v_{int(time.time()*1000)}"; t.tag_add(tag, start, end); t.tag_config(tg, foreground="blue", underline=1)
            t.tag_bind(tg, "<Button-1>", lambda e, p=filepath: self.voice_mgr.play_audio(p))
            t.tag_bind(tg, "<Enter>", lambda e: t.config(cursor="hand2")); t.tag_bind(tg, "<Leave>", lambda e: t.config(cursor=""))
            if save: save_history_message(ip, f"VOICE|{filepath}|[{time.strftime('%H:%M')}] {sender}: {txt}")
        else:
            t.insert("end", f"[{time.strftime('%H:%M')}] {sender}: {txt}\n")
            if save: save_history_message(ip, f"TEXT|[{time.strftime('%H:%M')}] {sender}: {txt}")
        t.config(state="disabled"); t.see("end")

    def msg_listener(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(('', MESSAGE_PORT))
        while True:
            try:
                data, addr = s.recvfrom(1024)
                msg = data.decode('utf-8', 'ignore')
                if not msg.startswith(CHANNEL_ID + ":"): continue
                msg = msg[len(CHANNEL_ID)+1:]
                ip = addr[0]
                if ip == MY_IP: continue

                if msg == "STATUS:I_ADDED_YOU":
                    friends_who_added_me.add(ip); self.root.after(0, self.update_user_list_trigger)
                elif msg == "STATUS:I_REMOVED_YOU":
                    if ip in friends_who_added_me: friends_who_added_me.remove(ip); self.root.after(0, self.update_user_list_trigger)
                elif msg == "STATUS:OFFLINE":
                    if ip in online_users: del online_users[ip]; self.root.after(0, self.update_user_list_trigger)
                
                elif msg.startswith("MSG:"):
                    _, name, content = msg.split(":", 2)
                    online_users[ip] = (name, time.time()) 
                    self.update_user_list_trigger()
                    if self.root.focus_displayof() is None: flash_window(self.root)
                    self.root.after(0, lambda: self.add_log(name, content, ip, True, switch=False))
                    
                    current_tab = self.nb.select()
                    chat_frame = self.chat_tabs.get(ip, {}).get('frame')
                    if not (chat_frame and chat_frame._w == current_tab):
                         unread_ips.add(ip); self.update_user_list_trigger()

                elif msg.startswith("GROUPMSG:"):
                    _, name, content = msg.split(":", 2)
                    if self.root.focus_displayof() is None: flash_window(self.root)
                    self.root.after(0, lambda: self.add_log(name, content, "GROUP", True, switch=False))
                    
                    current_tab = self.nb.select()
                    group_frame = self.chat_tabs.get("GROUP", {}).get('frame')
                    if not (group_frame and group_frame._w == current_tab):
                         unread_ips.add("GROUP"); self.update_user_list_trigger()
            except: break

    def on_close(self):
        self.disco.send_offline_signal()
        self.root.destroy()
        sys.exit(0)

    def run(self):
        self.root.mainloop()

if __name__ == "__main__":
    app = VoiceChatGUI()
    app.run()