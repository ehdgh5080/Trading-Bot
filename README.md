"""
notifier.py - 텔레그램 알림
진입, 청산, 에러, 일일 리포트 알림 전송
"""

import logging
import requests
from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

logger = logging.getLogger(__name__)


def send(message: str):
    """텔레그램 메시지 전송"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        logger.debug(f"[텔레그램 비활성화] {message}")
        return

    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(url, json={
            "chat_id":    TELEGRAM_CHAT_ID,
            "text":       message,
            "parse_mode": "HTML",
        }, timeout=5)
    except Exception as e:
        logger.warning(f"텔레그램 전송 실패: {e}")


def notify_entry(symbol: str, direction: str, price: float,
                 leverage: int, tp: float, sl: float, reason: str):
    """진입 알림"""
    emoji = "🟢" if direction == "LONG" else "🔴"
    msg = (
        f"{emoji} <b>진입</b>\n"
        f"코인: {symbol}\n"
        f"방향: {direction} ({leverage}x)\n"
        f"가격: {price:.4f}\n"
        f"TP:  {tp:.4f} (+{(tp/price-1)*100:.2f}%)\n"
        f"SL:  {sl:.4f} (-{(1-sl/price)*100:.2f}%)\n"
        f"사유: {reason}"
    )
    send(msg)


def notify_close(symbol: str, direction: str, entry: float,
                 exit_price: float, pnl: float, reason: str = ""):
    """청산 알림"""
    pnl_emoji = "💰" if pnl >= 0 else "💸"
    pct = (exit_price - entry) / entry * 100
    if direction == "SHORT":
        pct = -pct
    msg = (
        f"{pnl_emoji} <b>청산</b>\n"
        f"코인: {symbol}\n"
        f"방향: {direction}\n"
        f"진입가: {entry:.4f}\n"
        f"청산가: {exit_price:.4f} ({pct:+.2f}%)\n"
        f"PnL: {pnl:+.2f} USDT\n"
        f"{reason}"
    )
    send(msg)


def notify_error(message: str):
    """에러 알림"""
    send(f"⚠️ <b>에러</b>\n{message}")


def notify_daily_report(pnl: float, trades: int, win_rate: float, balance: float):
    """일일 리포트"""
    emoji = "📈" if pnl >= 0 else "📉"
    msg = (
        f"{emoji} <b>일일 리포트</b>\n"
        f"총 손익: {pnl:+.2f} USDT\n"
        f"거래 수: {trades}회\n"
        f"승률: {win_rate:.1f}%\n"
        f"현재 잔고: {balance:.2f} USDT"
    )
    send(msg)


def notify_halted(reason: str):
    """봇 정지 알림"""
    send(f"🛑 <b>봇 거래 중단</b>\n사유: {reason}")
