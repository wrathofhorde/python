"""세로형(스마트폰 비율) pygame 화면.

조작: 화면 탭/스페이스 = 다음 타석, A = 자동 진행 토글,
      E = 경기 끝까지, R = 새 경기, ESC = 종료
"""

from pathlib import Path

import pygame

from engine import Game, load_teams

W, H = 390, 844  # iPhone 14 정도의 논리 해상도
FPS = 30
AUTO_INTERVAL_MS = 700

BG = (18, 24, 32)
PANEL = (30, 40, 52)
TEXT = (230, 235, 240)
DIM = (140, 150, 165)
ACCENT = (255, 196, 61)
GREEN = (46, 125, 80)
RUNNER = (255, 196, 61)
EMPTY_BASE = (70, 82, 98)
OUT_ON = (230, 80, 70)
BTN = (52, 120, 220)
BTN_ALT = (70, 82, 98)

FONT_CANDIDATES = ["applesdgothicneo", "malgungothic", "nanumgothic", "notosanscjkkr"]


def _font(size: int, bold: bool = False) -> pygame.font.Font:
    for name in FONT_CANDIDATES:
        path = pygame.font.match_font(name, bold=bold)
        if path:
            return pygame.font.Font(path, size)
    return pygame.font.SysFont(None, size, bold=bold)


def _wrap(text: str, font: pygame.font.Font, width: int) -> list[str]:
    """한글은 띄어쓰기가 적어서 글자 단위로 줄바꿈."""
    lines, cur = [], ""
    for ch in text:
        if font.size(cur + ch)[0] > width:
            lines.append(cur)
            cur = ch.lstrip()
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


class GameView:
    def __init__(self, data_path: Path, seed: int | None):
        self.data_path = data_path
        self.seed = seed
        self.f_title = _font(26, bold=True)
        self.f_big = _font(20, bold=True)
        self.f_mid = _font(15)
        self.f_small = _font(13)
        self.btn_next = pygame.Rect(16, H - 76, 170, 56)
        self.btn_auto = pygame.Rect(W - 186, H - 76, 170, 56)
        self.new_game()

    def new_game(self) -> None:
        away, home = load_teams(self.data_path, 2)
        self.game = Game(away, home, seed=self.seed)
        self.seed = None if self.seed is None else self.seed + 1
        self.feed: list[str] = list(self.game.log)
        self.auto = False
        self.last_step = 0

    def step(self) -> None:
        self.feed.extend(self.game.play_next())

    # ---------- 그리기 ----------

    def draw(self, s: pygame.Surface) -> None:
        s.fill(BG)
        title = self.f_title.render("낫아웃", True, ACCENT)
        s.blit(title, (16, 14))
        sub = self.f_small.render("NOT OUT · 데모", True, DIM)
        s.blit(sub, (16 + title.get_width() + 10, 24))

        self._draw_scoreboard(s, 56)
        self._draw_situation(s, 168)
        self._draw_feed(s, pygame.Rect(16, 316, W - 32, H - 316 - 92))
        self._draw_buttons(s)

    def _draw_scoreboard(self, s: pygame.Surface, y: int) -> None:
        g = self.game
        pygame.draw.rect(s, PANEL, (16, y, W - 32, 100), border_radius=12)
        a, h = g.score
        for row, (team, runs, active) in enumerate(
            ((g.away, a, g.top), (g.home, h, not g.top))
        ):
            ry = y + 14 + row * 42
            color = TEXT if active and not g.is_over else DIM
            if active and not g.is_over:
                pygame.draw.circle(s, pygame.Color(team.color), (32, ry + 14), 5)
            s.blit(self.f_big.render(team.name, True, color), (44, ry))
            st = g.stats[row]
            he = self.f_small.render(f"H {st.hits}  E {st.errors}", True, DIM)
            s.blit(he, (W - 120 - he.get_width(), ry + 6))
            sc = self.f_title.render(str(runs), True, color)
            s.blit(sc, (W - 40 - sc.get_width(), ry - 2))

    def _draw_situation(self, s: pygame.Surface, y: int) -> None:
        g = self.game
        pygame.draw.rect(s, PANEL, (16, y, W - 32, 136), border_radius=12)

        label = "경기 종료" if g.is_over else g.inning_label()
        s.blit(self.f_big.render(label, True, ACCENT), (32, y + 14))

        # 아웃 카운트
        s.blit(self.f_small.render("OUT", True, DIM), (32, y + 50))
        for i in range(2):
            color = OUT_ON if i < g.outs and not g.is_over else EMPTY_BASE
            pygame.draw.circle(s, color, (78 + i * 22, y + 59), 7)

        # 다음 타자 vs 투수
        if not g.is_over:
            nb = g.batting.lineup[g.batting.order_idx]
            s.blit(self.f_small.render(f"타자  {nb.name} ({nb.position})", True, TEXT), (32, y + 80))
            s.blit(self.f_small.render(f"투수  {g.fielding.pitcher.name} ({g.pitching_lines[g.fielding.pitcher].pitches}구)", True, TEXT), (32, y + 102))
        else:
            for i, line in enumerate(_wrap(g.result_text, self.f_mid, 190)):
                s.blit(self.f_mid.render(line, True, TEXT), (32, y + 80 + i * 22))

        # 다이아몬드
        cx, cy, d = W - 100, y + 72, 34
        pygame.draw.polygon(s, GREEN, [(cx, cy - d - 8), (cx + d + 8, cy), (cx, cy + d + 8), (cx - d - 8, cy)])
        spots = [(cx + d, cy), (cx, cy - d), (cx - d, cy)]  # 1, 2, 3루
        for (bx, by), runner in zip(spots, g.bases):
            sq = 11
            pts = [(bx, by - sq), (bx + sq, by), (bx, by + sq), (bx - sq, by)]
            pygame.draw.polygon(s, RUNNER if runner and not g.is_over else EMPTY_BASE, pts)
        pygame.draw.polygon(s, TEXT, [(cx - 7, cy + d - 4), (cx + 7, cy + d - 4), (cx + 7, cy + d + 3), (cx, cy + d + 9), (cx - 7, cy + d + 3)])

    def _draw_feed(self, s: pygame.Surface, area: pygame.Rect) -> None:
        pygame.draw.rect(s, PANEL, area, border_radius=12)
        inner_w = area.width - 24
        line_h = 20
        rendered: list[tuple[str, tuple[int, int, int]]] = []
        for entry in self.feed:
            is_header = entry.startswith("──") or entry.startswith("■")
            is_big = "득점" in entry or "낫아웃" in entry or "홈런" in entry
            color = ACCENT if is_header else (TEXT if is_big else DIM)
            for line in _wrap(entry, self.f_small, inner_w):
                rendered.append((line, color))
            rendered.append(("", DIM))
        max_lines = (area.height - 20) // line_h
        visible = rendered[-max_lines:]  # 최신 내용이 아래쪽
        prev_clip = s.get_clip()
        s.set_clip(area)
        y = area.y + 10
        for line, color in visible:
            s.blit(self.f_small.render(line, True, color), (area.x + 12, y))
            y += line_h
        s.set_clip(prev_clip)

    def _draw_buttons(self, s: pygame.Surface) -> None:
        over = self.game.is_over
        next_label = "새 경기" if over else "다음 타석"
        auto_label = "자동 정지" if self.auto else "자동 진행"
        for rect, label, color in (
            (self.btn_next, next_label, BTN),
            (self.btn_auto, auto_label, BTN_ALT if not self.auto else OUT_ON),
        ):
            pygame.draw.rect(s, color, rect, border_radius=14)
            t = self.f_big.render(label, True, TEXT)
            s.blit(t, t.get_rect(center=rect.center))

    # ---------- 입력 ----------

    def handle(self, ev: pygame.event.Event) -> bool:
        if ev.type == pygame.QUIT:
            return False
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                return False
            if ev.key == pygame.K_SPACE:
                self._press_next()
            elif ev.key == pygame.K_a:
                self.auto = not self.auto
            elif ev.key == pygame.K_e:
                while not self.game.is_over:
                    self.step()
            elif ev.key == pygame.K_r:
                self.new_game()
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.btn_auto.collidepoint(ev.pos):
                self.auto = not self.auto
            else:
                self._press_next()
        return True

    def _press_next(self) -> None:
        if self.game.is_over:
            self.new_game()
        else:
            self.step()

    def update(self, now: int) -> None:
        if self.auto and not self.game.is_over and now - self.last_step >= AUTO_INTERVAL_MS:
            self.step()
            self.last_step = now
        if self.game.is_over:
            self.auto = False


def run_gui(data_path: Path, seed: int | None = None) -> None:
    pygame.init()
    pygame.display.set_caption("낫아웃")
    screen = pygame.display.set_mode((W, H))
    clock = pygame.time.Clock()
    view = GameView(data_path, seed)
    running = True
    while running:
        for ev in pygame.event.get():
            if not view.handle(ev):
                running = False
        view.update(pygame.time.get_ticks())
        view.draw(screen)
        pygame.display.flip()
        clock.tick(FPS)
    pygame.quit()
