"""
executor.py - Gate.io 선물 주문 실행
진입, 청산, 레버리지 설정, TP/SL 등록
"""

import ccxt
import logging
from config import GATE_API_KEY, GATE_API_SECRET, TESTNET

logger = logging.getLogger(__name__)


def get_exchange():
    """Gate.io 선물 거래소 객체"""
    params = {
        "apiKey": GATE_API_KEY,
        "secret": GATE_API_SECRET,
        "options": {"defaultType": "swap"},
    }
    if TESTNET:
        params["urls"] = {
            "api": {
                "swap": "https://fx-api-testnet.gateio.ws/api/v4",
            }
        }
        logger.info("⚠️  테스트넷 모드로 실행 중 (실제 돈 사용 안 함)")
    return ccxt.gate(params)


def set_leverage(exchange, symbol: str, leverage: int):
    """레버리지 설정"""
    try:
        exchange.set_leverage(leverage, symbol)
        logger.info(f"⚙️  {symbol} 레버리지 {leverage}x 설정 완료")
    except Exception as e:
        logger.warning(f"레버리지 설정 실패 (이미 설정됐을 수 있음): {e}")


def get_balance(exchange) -> float:
    """USDT 잔고 조회"""
    try:
        balance = exchange.fetch_balance()
        usdt = balance.get("USDT", {}).get("free", 0)
        logger.info(f"💳 잔고: {usdt:.2f} USDT")
        return float(usdt)
    except Exception as e:
        logger.error(f"잔고 조회 실패: {e}")
        return 0.0


def calculate_contracts(exchange, symbol: str, usdt_amount: float, price: float) -> float:
    """
    USDT 금액을 계약 수량으로 변환
    Gate.io 선물은 계약 단위로 주문
    """
    try:
        market = exchange.market(symbol)
        contract_size = market.get("contractSize", 1)
        amount = usdt_amount / (price * contract_size)
        # 최소 수량 체크
        min_amount = market.get("limits", {}).get("amount", {}).get("min", 1)
        amount = max(amount, min_amount)
        return exchange.amount_to_precision(symbol, amount)
    except Exception as e:
        logger.error(f"수량 계산 실패: {e}")
        return 1


def open_position(
    exchange,
    symbol: str,
    direction: str,
    usdt_amount: float,
    leverage: int,
    sl_pct: float,
    tp_pct: float,
) -> dict | None:
    """
    포지션 진입
    반환: 주문 정보 딕셔너리 or None (실패 시)
    """
    try:
        # 레버리지 설정
        set_leverage(exchange, symbol, leverage)

        # 현재가 조회
        ticker = exchange.fetch_ticker(symbol)
        price  = ticker["last"]

        # 방향 설정
        side = "buy" if direction == "LONG" else "sell"

        # 수량 계산
        contracts = calculate_contracts(exchange, symbol, usdt_amount, price)

        # TP/SL 가격 계산
        if direction == "LONG":
            tp_price = price * (1 + tp_pct)
            sl_price = price * (1 - sl_pct)
        else:
            tp_price = price * (1 - tp_pct)
            sl_price = price * (1 + sl_pct)

        logger.info(
            f"📤 주문 시도: {symbol} {direction} {contracts}계약 | "
            f"가격={price:.4f} TP={tp_price:.4f} SL={sl_price:.4f}"
        )

        if TESTNET:
            # 테스트넷: 실제 주문 없이 로그만
            logger.info("(테스트넷 모드: 실제 주문 생략)")
            return {
                "symbol":    symbol,
                "direction": direction,
                "price":     price,
                "contracts": contracts,
                "tp_price":  tp_price,
                "sl_price":  sl_price,
                "order_id":  "TEST_ORDER",
            }

        # 시장가 진입
        order = exchange.create_order(
            symbol=symbol,
            type="market",
            side=side,
            amount=contracts,
        )

        entry_price = order.get("average") or order.get("price") or price

        # TP 주문 (지정가 청산)
        tp_side = "sell" if direction == "LONG" else "buy"
        exchange.create_order(
            symbol=symbol,
            type="limit",
            side=tp_side,
            amount=contracts,
            price=exchange.price_to_precision(symbol, tp_price),
            params={"reduceOnly": True},
        )

        # SL 주문 (스탑로스)
        exchange.create_order(
            symbol=symbol,
            type="stop",
            side=tp_side,
            amount=contracts,
            price=exchange.price_to_precision(symbol, sl_price),
            params={"reduceOnly": True, "stopPrice": sl_price},
        )

        logger.info(f"✅ 진입 완료: {symbol} {direction} @ {entry_price:.4f}")

        return {
            "symbol":    symbol,
            "direction": direction,
            "price":     entry_price,
            "contracts": contracts,
            "tp_price":  tp_price,
            "sl_price":  sl_price,
            "order_id":  order.get("id"),
        }

    except Exception as e:
        logger.error(f"❌ 주문 실패 {symbol}: {e}")
        return None


def close_position(exchange, symbol: str, direction: str, contracts) -> bool:
    """포지션 청산 (시장가)"""
    try:
        side = "sell" if direction == "LONG" else "buy"
        exchange.create_order(
            symbol=symbol,
            type="market",
            side=side,
            amount=contracts,
            params={"reduceOnly": True},
        )
        logger.info(f"✅ 청산 완료: {symbol}")
        return True
    except Exception as e:
        logger.error(f"❌ 청산 실패 {symbol}: {e}")
        return False
