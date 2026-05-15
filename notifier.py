"""
main.py - 메인 루프
봇 전체를 실행하는 진입점
"""

import time
import logging
import logging.handlers
from datetime import datetime

import ccxt

import config
from screener    import get_exchange as get_screener_exchange, run_screening
from analyzer    import analyze
from risk_manager import RiskManager
from executor    import get_exchange, get_balance, open_position
from notifier    import send, notify_entry, notify_error, notify_halted

# ─────────────────────────────────────────
# 로깅 설정
# ─────────────────────────────────────────
def setup_logging():
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # 콘솔 출력
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)

    # 파일 저장 (일별 로테이션)
    file_handler = logging.handlers.TimedRotatingFileHandler(
        config.LOG_FILE, when="midnight", backupCount=30, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logging.getLogger(__name__)


# ─────────────────────────────────────────
# 메인 봇 클래스
# ─────────────────────────────────────────
class GateBot:
    def __init__(self):
        self.logger       = logging.getLogger(self.__class__.__name__)
        self.exchange     = get_exchange()
        self.risk         = RiskManager()
        self.last_screening_time = 0
        self.screened_coins      = []   # 스크리닝 통과 알트
        self.trade_history       = []   # 거래 기록

    def run_screening_if_due(self):
        """스크리닝 주기 도달 시 실행"""
        now = time.time()
        if now - self.last_screening_time >= config.SCREENING_INTERVAL:
            self.screened_coins      = run_screening(self.exchange)
            self.last_screening_time = now

    def get_watchlist(self) -> list[str]:
        """
        분석 대상 코인 목록 반환
        메인 코인 + 스크리닝 통과 알트 (상위 2개)
        """
        main = [c.replace("_", "/") + ":USDT" for c in config.MAIN_COINS]

        # 스크리닝 알트: ACCUMULATION 또는 MOMENTUM 신호만 포함
        alts = [
            c["symbol"] for c in self.screened_coins
            if c["signal_type"] in ("ACCUMULATION", "MOMENTUM", "VOLUME_SPIKE")
        ][:config.MAX_ALT_POSITIONS]

        return main + alts

    def process_coin(self, symbol: str, balance: float):
        """단일 코인 분석 → 신호 → 진입 판단"""
        result = analyze(self.exchange, symbol)
        regime = result["regime"]
        signal = result["signal"]

        if signal["direction"] == "NONE":
            return

        direction = signal["direction"]
        strength  = signal["strength"]

        # 진입 가능 여부 체크
        can_enter, reason = self.risk.can_enter(symbol, regime)
        if not can_enter:
            self.logger.info(f"진입 스킵 ({symbol}): {reason}")
            return

        # 포지션 사이즈 계산
        sizing = self.risk.calculate_position_size(
            balance=balance,
            price=result["indicators"]["price"],
            regime=regime,
            signal_strength=strength,
        )

        # 주문 실행
        order = open_position(
            exchange=self.exchange,
            symbol=symbol,
            direction=direction,
            usdt_amount=sizing["usdt_amount"],
            leverage=sizing["leverage"],
            sl_pct=sizing["sl_pct"],
            tp_pct=sizing["tp_pct"],
        )

        if order is None:
            notify_error(f"{symbol} 주문 실패")
            return

        # 리스크 매니저에 등록
        self.risk.register_position(
            symbol=symbol,
            direction=direction,
            entry_price=order["price"],
            usdt_amount=sizing["usdt_amount"],
            sl_pct=sizing["sl_pct"],
            tp_pct=sizing["tp_pct"],
        )

        # 텔레그램 알림
        notify_entry(
            symbol=symbol,
            direction=direction,
            price=order["price"],
            leverage=sizing["leverage"],
            tp=order["tp_price"],
            sl=order["sl_price"],
            reason=signal["reason"],
        )

        self.trade_history.append({
            "time":      datetime.now().isoformat(),
            "symbol":    symbol,
            "direction": direction,
            "regime":    regime,
            "price":     order["price"],
        })

    def run(self):
        """메인 루프"""
        self.logger.info("=" * 50)
        self.logger.info("🤖 Gate.io 자율 트레이딩 봇 시작")
        self.logger.info(f"   메인 코인: {config.MAIN_COINS}")
        self.logger.info(f"   루프 주기: {config.MAIN_LOOP_INTERVAL}초")
        self.logger.info(f"   테스트넷: {config.TESTNET}")
        self.logger.info("=" * 50)

        send("🤖 봇 시작")

        while True:
            try:
                loop_start = time.time()
                self.logger.info(f"\n── 루프 시작: {datetime.now().strftime('%H:%M:%S')} ──")

                # 봇 정지 상태 체크
                if self.risk.is_halted:
                    notify_halted("일일 손실 한도 도달")
                    self.logger.warning("봇 정지 상태 - 다음 날까지 대기")
                    time.sleep(3600)
                    continue

                # 잔고 조회
                balance = get_balance(self.exchange)
                if balance < 10:
                    self.logger.warning(f"잔고 부족: {balance:.2f} USDT")
                    time.sleep(60)
                    continue

                # 알트 스크리닝 (주기마다)
                self.run_screening_if_due()

                # 감시 코인 목록
                watchlist = self.get_watchlist()
                self.logger.info(f"감시 중: {watchlist}")

                # 코인별 분석 + 진입 판단
                for symbol in watchlist:
                    try:
                        self.process_coin(symbol, balance)
                        time.sleep(1)  # API 레이트리밋 방지
                    except Exception as e:
                        self.logger.error(f"{symbol} 처리 중 에러: {e}")

                # 리스크 상태 출력
                status = self.risk.get_status()
                self.logger.info(
                    f"📊 상태: 포지션 {status['open_positions']}개 | "
                    f"오늘 PnL {status['daily_pnl']:+.2f} USDT"
                )

                # 다음 루프까지 대기
                elapsed = time.time() - loop_start
                sleep_time = max(0, config.MAIN_LOOP_INTERVAL - elapsed)
                self.logger.info(f"⏳ 다음 루프까지 {sleep_time:.0f}초 대기")
                time.sleep(sleep_time)

            except KeyboardInterrupt:
                self.logger.info("🛑 봇 수동 종료")
                send("🛑 봇 종료됨")
                break
            except Exception as e:
                self.logger.error(f"루프 에러: {e}")
                notify_error(str(e))
                time.sleep(30)


# ─────────────────────────────────────────
# 실행
# ─────────────────────────────────────────
if __name__ == "__main__":
    setup_logging()
    bot = GateBot()
    bot.run()
