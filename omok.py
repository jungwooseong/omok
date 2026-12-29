# -*- coding: utf-8 -*-
"""
2인 네트워크 오목 (tkinter + TCP)
- 한 명은 "방 만들기"(호스트), 다른 한 명은 "접속하기"
- 룰: 15x15, 흑 선공, 정확히 5목 승리(6목 이상 장목은 승리 아님), 흑/백 모두 3-3(쌍삼) 금지
"""
import json
import queue
import socket
import threading
import tkinter as tk
from tkinter import messagebox

BOARD_N = 15
CELL = 38
MARGIN = 30
STONE_R = 16
DEFAULT_PORT = 5000

EMPTY, BLACK, WHITE = 0, 1, 2
COLOR_NAME = {BLACK: "흑", WHITE: "백"}
DIRS = [(1, 0), (0, 1), (1, 1), (1, -1)]


# ---------------------------------------------------------------- 룰 ----
class Board:
    def __init__(self):
        self.grid = [[EMPTY] * BOARD_N for _ in range(BOARD_N)]
        self.moves = []

    def inside(self, x, y):
        return 0 <= x < BOARD_N and 0 <= y < BOARD_N

    def get(self, x, y):
        return self.grid[y][x] if self.inside(x, y) else -1

    def run_length(self, x, y, dx, dy, color):
        """(x,y)를 포함한 dx,dy 방향 연속 돌 개수와 양 끝 좌표"""
        n = 1
        a, b = x + dx, y + dy
        while self.get(a, b) == color:
            n += 1
            a, b = a + dx, b + dy
        end1 = (a, b)
        a, b = x - dx, y - dy
        while self.get(a, b) == color:
            n += 1
            a, b = a - dx, b - dy
        end2 = (a, b)
        return n, end1, end2

    def is_five(self, x, y, color):
        for dx, dy in DIRS:
            n, _, _ = self.run_length(x, y, dx, dy, color)
            if n == 5:
                return True
        return False

    def _open_three_in_dir(self, x, y, dx, dy, color):
        """(x,y)에 돌이 놓인 상태에서, 이 방향에 열린 3이 있는지:
        한 수 더 두면 양끝이 열린 4(열린 사)가 되는지로 판정"""
        for k in range(-4, 5):
            if k == 0:
                continue
            px, py = x + dx * k, y + dy * k
            if self.get(px, py) != EMPTY:
                continue
            self.grid[py][px] = color
            n, e1, e2 = self.run_length(x, y, dx, dy, color)
            ok = False
            if n == 4 and self.get(*e1) == EMPTY and self.get(*e2) == EMPTY:
                # 열린 4의 양 끝에 두었을 때 장목이 되면 진짜 열린 4가 아님
                ok = (self.get(e1[0] + dx, e1[1] + dy) != color and
                      self.get(e2[0] - dx, e2[1] - dy) != color)
            self.grid[py][px] = EMPTY
            if ok:
                return True
        return False

    def is_double_three(self, x, y, color):
        self.grid[y][x] = color
        try:
            if self.is_five(x, y, color):
                return False  # 5목이 되면 금수보다 승리 우선
            cnt = sum(1 for dx, dy in DIRS
                      if self._open_three_in_dir(x, y, dx, dy, color))
            return cnt >= 2
        finally:
            self.grid[y][x] = EMPTY

    def place(self, x, y, color):
        self.grid[y][x] = color
        self.moves.append((x, y, color))

    def full(self):
        return len(self.moves) >= BOARD_N * BOARD_N


# ------------------------------------------------------------ 네트워크 ----
class Connection:
    """JSON 한 줄 단위로 메시지를 주고받는 TCP 연결"""

    def __init__(self, inbox):
        self.inbox = inbox
        self.sock = None
        self.server = None
        self.alive = False
        self.closed = False

    def host(self, port):
        def run():
            try:
                srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                srv.bind(("0.0.0.0", port))
                srv.listen(1)
                self.server = srv
                conn, addr = srv.accept()
                srv.close()
                self.server = None
                self._start(conn)
                self.inbox.put({"type": "_connected", "peer": addr[0]})
            except OSError as e:
                if not self.closed:  # 사용자가 직접 취소한 경우는 무시
                    self.inbox.put({"type": "_error", "msg": str(e)})
        threading.Thread(target=run, daemon=True).start()

    def join(self, ip, port):
        def run():
            try:
                s = socket.create_connection((ip, port), timeout=10)
                s.settimeout(None)
                self._start(s)
                self.inbox.put({"type": "_connected", "peer": ip})
            except OSError as e:
                self.inbox.put({"type": "_error", "msg": str(e)})
        threading.Thread(target=run, daemon=True).start()

    def _start(self, s):
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        self.sock = s
        self.alive = True
        threading.Thread(target=self._recv_loop, daemon=True).start()

    def _recv_loop(self):
        buf = b""
        try:
            while True:
                data = self.sock.recv(4096)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        try:
                            self.inbox.put(json.loads(line.decode("utf-8")))
                        except ValueError:
                            pass
        except OSError:
            pass
        if self.alive:
            self.alive = False
            self.inbox.put({"type": "_disconnected"})

    def send(self, msg):
        if not self.alive:
            return
        try:
            self.sock.sendall((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError:
            self.alive = False
            self.inbox.put({"type": "_disconnected"})

    def close(self):
        self.closed = True
        self.alive = False
        for s in (self.sock, self.server):
            if s:
                try:
                    s.close()
                except OSError:
                    pass
        self.sock = self.server = None


def local_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # 실제 전송 없음, 기본 경로 IP 확인용
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips) or ["127.0.0.1"]


# ------------------------------------------------------------------ GUI ----
class App:
    def __init__(self, root):
        self.root = root
        root.title("오목")
        root.resizable(False, False)
        self.inbox = queue.Queue()
        self.conn = None
        self.my_name = ""
        self.peer_name = "상대"
        if self.conn:
            self.conn.close()
        self.is_host = False
        self.my_color = BLACK
        self.board = Board()
        self.turn = BLACK
        self.game_over = True
        self.game_no = 0
        self.hover = None

        self.frame = None
        self.show_lobby()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(50, self.poll)

    # ---------- 로비 ----------
    def clear(self):
        if self.frame:
            self.frame.destroy()
        self.frame = tk.Frame(self.root, padx=20, pady=20)
        self.frame.pack()

    def show_lobby(self):
        self.clear()
        f = self.frame
        tk.Label(f, text="● 오목 ○", font=("맑은 고딕", 22, "bold")).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        tk.Label(f, text="닉네임").grid(row=1, column=0, sticky="e", padx=5)
        self.name_var = tk.StringVar(value=self.my_name or "플레이어")
        tk.Entry(f, textvariable=self.name_var, width=22).grid(row=1, column=1, pady=3)

        tk.Label(f, text="포트").grid(row=2, column=0, sticky="e", padx=5)
        self.port_var = tk.StringVar(value=str(DEFAULT_PORT))
        tk.Entry(f, textvariable=self.port_var, width=22).grid(row=2, column=1, pady=3)

        box1 = tk.LabelFrame(f, text=" 방 만들기 (내가 호스트) ", padx=10, pady=8)
        box1.grid(row=3, column=0, columnspan=2, sticky="we", pady=(12, 6))
        tk.Label(box1, text="내 PC IP: " + ", ".join(local_ips()), fg="#555").pack(anchor="w")
        tk.Button(box1, text="방 만들기", width=20, command=self.do_host).pack(pady=(6, 0))

        box2 = tk.LabelFrame(f, text=" 접속하기 ", padx=10, pady=8)
        box2.grid(row=4, column=0, columnspan=2, sticky="we", pady=6)
        row = tk.Frame(box2)
        row.pack()
        tk.Label(row, text="호스트 IP").pack(side="left")
        self.ip_var = tk.StringVar(value="")
        tk.Entry(row, textvariable=self.ip_var, width=20).pack(side="left", padx=5)
        tk.Button(box2, text="접속하기", width=20, command=self.do_join).pack(pady=(6, 0))

        self.status_lbl = tk.Label(f, text="", fg="#1a5fb4", wraplength=320, justify="left")
        self.status_lbl.grid(row=5, column=0, columnspan=2, pady=(10, 0))

    def _read_lobby(self):
        name = self.name_var.get().strip() or "플레이어"
        try:
            port = int(self.port_var.get())
            assert 1 <= port <= 65535
        except (ValueError, AssertionError):
            messagebox.showerror("오류", "포트 번호가 올바르지 않습니다.")
            return None
        self.my_name = name[:16]
        return port

    def do_host(self):
        port = self._read_lobby()
        if port is None:
            return
        if self.conn:
            self.conn.close()
        self.is_host = True
        self.conn = Connection(self.inbox)
        self.conn.host(port)
        self.status_lbl.config(text=f"포트 {port}에서 상대를 기다리는 중...\n"
                                    f"상대에게 내 공인 IP와 포트 {port}를 알려주세요.")

    def do_join(self):
        port = self._read_lobby()
        if port is None:
            return
        ip = self.ip_var.get().strip()
        if not ip:
            messagebox.showerror("오류", "호스트 IP를 입력하세요.")
            return
        if self.conn:
            self.conn.close()
        self.is_host = False
        self.conn = Connection(self.inbox)
        self.conn.join(ip, port)
        self.status_lbl.config(text=f"{ip}:{port} 에 접속 중...")

    # ---------- 게임 화면 ----------
    def show_game(self):
        self.clear()
        f = self.frame
        size = MARGIN * 2 + CELL * (BOARD_N - 1)

        left = tk.Frame(f)
        left.pack(side="left")
        self.info_lbl = tk.Label(left, text="", font=("맑은 고딕", 12, "bold"))
        self.info_lbl.pack(pady=(0, 6))
        self.canvas = tk.Canvas(left, width=size, height=size, bg="#DCB35C", highlightthickness=0)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Leave>", lambda e: self.set_hover(None))

        right = tk.Frame(f, padx=12)
        right.pack(side="left", fill="y")
        self.players_lbl = tk.Label(right, text="", justify="left", font=("맑은 고딕", 10))
        self.players_lbl.pack(anchor="w")
        tk.Label(right, text="채팅").pack(anchor="w", pady=(10, 0))
        chat_frame = tk.Frame(right)
        chat_frame.pack(fill="both", expand=True)
        self.chat = tk.Text(chat_frame, width=30, height=24, state="disabled", wrap="word")
        sb = tk.Scrollbar(chat_frame, command=self.chat.yview)
        self.chat.config(yscrollcommand=sb.set)
        self.chat.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.chat.tag_config("sys", foreground="#888")
        self.chat.tag_config("me", foreground="#1a5fb4")
        self.chat.tag_config("peer", foreground="#a51d2d")

        self.chat_var = tk.StringVar()
        e = tk.Entry(right, textvariable=self.chat_var)
        e.pack(fill="x", pady=4)
        e.bind("<Return>", self.send_chat)

        btns = tk.Frame(right)
        btns.pack(fill="x")
        self.restart_btn = tk.Button(btns, text="다시하기 요청", command=self.request_restart)
        self.restart_btn.pack(side="left", expand=True, fill="x")
        tk.Button(btns, text="나가기", command=self.leave).pack(side="left", expand=True, fill="x", padx=(4, 0))

        tk.Label(right, text="룰: 정확히 5목 승리 · 6목↑ 무효 · 3-3 금지",
                 fg="#777", font=("맑은 고딕", 8)).pack(anchor="w", pady=(6, 0))

    def new_game(self):
        # 호스트가 1판 흑, 이후 판마다 색을 바꿈
        host_black = (self.game_no % 2 == 0)
        self.my_color = BLACK if (self.is_host == host_black) else WHITE
        self.board = Board()
        self.turn = BLACK
        self.game_over = False
        self.hover = None
        self.game_no += 1
        self.log(f"--- {self.game_no}번째 판 시작: 나는 {COLOR_NAME[self.my_color]} ---", "sys")
        self.refresh()

    def refresh(self):
        me = f"{self.my_name} ({COLOR_NAME[self.my_color]})"
        other = WHITE if self.my_color == BLACK else BLACK
        peer = f"{self.peer_name} ({COLOR_NAME[other]})"
        self.players_lbl.config(text=f"나: {me}\n상대: {peer}")
        if not self.game_over:
            if self.turn == self.my_color:
                self.info_lbl.config(text=f"내 차례 ({COLOR_NAME[self.my_color]})", fg="#1a5fb4")
            else:
                self.info_lbl.config(text=f"상대 차례 ({COLOR_NAME[self.turn]})", fg="#444")
        self.draw()

    def px(self, i):
        return MARGIN + i * CELL

    def draw(self):
        c = self.canvas
        c.delete("all")
        for i in range(BOARD_N):
            c.create_line(self.px(0), self.px(i), self.px(BOARD_N - 1), self.px(i))
            c.create_line(self.px(i), self.px(0), self.px(i), self.px(BOARD_N - 1))
        for sx, sy in [(3, 3), (3, 11), (11, 3), (11, 11), (7, 7)]:
            c.create_oval(self.px(sx) - 3, self.px(sy) - 3, self.px(sx) + 3, self.px(sy) + 3, fill="black")

        if self.hover and not self.game_over and self.turn == self.my_color:
            hx, hy = self.hover
            if self.board.get(hx, hy) == EMPTY:
                col = "#333" if self.my_color == BLACK else "#f5f5f5"
                c.create_oval(self.px(hx) - STONE_R, self.px(hy) - STONE_R,
                              self.px(hx) + STONE_R, self.px(hy) + STONE_R,
                              fill=col, outline="", stipple="gray50")

        for y in range(BOARD_N):
            for x in range(BOARD_N):
                v = self.board.grid[y][x]
                if v:
                    fill = "black" if v == BLACK else "white"
                    c.create_oval(self.px(x) - STONE_R, self.px(y) - STONE_R,
                                  self.px(x) + STONE_R, self.px(y) + STONE_R,
                                  fill=fill, outline="#222")
        if self.board.moves:
            lx, ly, _ = self.board.moves[-1]
            c.create_oval(self.px(lx) - 4, self.px(ly) - 4, self.px(lx) + 4, self.px(ly) + 4,
                          fill="red", outline="")

    def to_cell(self, ex, ey):
        x = round((ex - MARGIN) / CELL)
        y = round((ey - MARGIN) / CELL)
        return (x, y) if self.board.inside(x, y) else None

    def set_hover(self, cell):
        if cell != self.hover:
            self.hover = cell
            self.draw()

    def on_motion(self, e):
        self.set_hover(self.to_cell(e.x, e.y))

    def on_click(self, e):
        if self.game_over or self.turn != self.my_color:
            return
        cell = self.to_cell(e.x, e.y)
        if not cell or self.board.get(*cell) != EMPTY:
            return
        x, y = cell
        if self.board.is_double_three(x, y, self.my_color):
            self.info_lbl.config(text="3-3(쌍삼) 금지 자리입니다!", fg="#c01c28")
            return
        self.conn.send({"type": "move", "x": x, "y": y})
        self.apply_move(x, y, self.my_color)

    def apply_move(self, x, y, color):
        self.board.place(x, y, color)
        if self.board.is_five(x, y, color):
            self.game_over = True
            self.draw()
            win = color == self.my_color
            self.info_lbl.config(text="승리! 🎉" if win else "패배...", fg="#26a269" if win else "#c01c28")
            self.log(f"{COLOR_NAME[color]} 승리!", "sys")
            return
        if self.board.full():
            self.game_over = True
            self.info_lbl.config(text="무승부", fg="#444")
            self.draw()
            return
        self.turn = WHITE if color == BLACK else BLACK
        self.refresh()

    # ---------- 채팅 / 기타 ----------
    def log(self, text, tag="sys"):
        if not hasattr(self, "chat") or not self.chat.winfo_exists():
            return
        self.chat.config(state="normal")
        self.chat.insert("end", text + "\n", tag)
        self.chat.see("end")
        self.chat.config(state="disabled")

    def send_chat(self, _=None):
        t = self.chat_var.get().strip()
        if not t or not self.conn or not self.conn.alive:
            return
        self.chat_var.set("")
        self.conn.send({"type": "chat", "text": t[:300]})
        self.log(f"{self.my_name}: {t}", "me")

    def request_restart(self):
        if not self.conn or not self.conn.alive:
            return
        self.conn.send({"type": "restart_req"})
        self.log("다시하기를 요청했습니다.", "sys")

    def leave(self):
        if self.conn:
            self.conn.send({"type": "bye"})
            self.conn.close()
            self.conn = None
        self.game_no = 0
        self.show_lobby()

    def on_close(self):
        if self.conn:
            self.conn.send({"type": "bye"})
            self.conn.close()
        self.root.destroy()

    # ---------- 메시지 처리 ----------
    def poll(self):
        try:
            while True:
                self.handle(self.inbox.get_nowait())
        except queue.Empty:
            pass
        self.root.after(50, self.poll)

    def handle(self, m):
        t = m.get("type")
        if t == "_connected":
            self.conn.send({"type": "hello", "name": self.my_name})
            self.peer_name = "상대"
            self.game_no = 0
            self.show_game()
            self.log(f"{m.get('peer')} 와 연결되었습니다.", "sys")
            self.new_game()
        elif t == "_error":
            if hasattr(self, "status_lbl") and self.status_lbl.winfo_exists():
                self.status_lbl.config(text="연결 실패: " + m.get("msg", ""), fg="#c01c28")
            self.conn = None
        elif t == "_disconnected" or t == "bye":
            if self.conn:
                self.conn.close()
                self.conn = None
                self.game_over = True
                self.log("상대와의 연결이 끊어졌습니다.", "sys")
                if hasattr(self, "info_lbl") and self.info_lbl.winfo_exists():
                    self.info_lbl.config(text="연결 끊김 - [나가기]로 로비로", fg="#c01c28")
        elif t == "hello":
            self.peer_name = str(m.get("name", "상대"))[:16]
            self.log(f"상대 닉네임: {self.peer_name}", "sys")
            self.refresh()
        elif t == "move":
            x, y = m.get("x"), m.get("y")
            other = WHITE if self.my_color == BLACK else BLACK
            if (not self.game_over and self.turn == other and isinstance(x, int)
                    and isinstance(y, int) and self.board.get(x, y) == EMPTY):
                self.apply_move(x, y, other)
        elif t == "chat":
            self.log(f"{self.peer_name}: {m.get('text', '')}", "peer")
        elif t == "restart_req":
            if messagebox.askyesno("다시하기", f"{self.peer_name}님이 다시하기를 요청했습니다.\n수락할까요?"):
                self.conn.send({"type": "restart_ok"})
                self.new_game()
            else:
                self.conn.send({"type": "restart_no"})
        elif t == "restart_ok":
            self.log("상대가 다시하기를 수락했습니다.", "sys")
            self.new_game()
        elif t == "restart_no":
            self.log("상대가 다시하기를 거절했습니다.", "sys")


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
