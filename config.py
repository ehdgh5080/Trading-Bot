"""
analyzer.py - 시장 국면 분석 + 매매 신호 생성
차트를 읽고 지금이 어떤 상황인지 판단한 뒤 진입 신호를 만듦
"""

import ccxt
import pandas as pd
import pandas_ta as ta
import logging
from config import (
    GATE_API_KEY, GATE_API_SECRET,
    ADX_TREND_THRESHOLD, ADX_RANGE_THRESHOLD,
    ATR_VOLATILE_RATIO, VOLUME_SPIKE_RATIO,
    RSI_OVERSOLD, RSI_OVERBOUGHT,
    EMA_SHORT, EMA_LONG, EMA_TREND,
    CANDLE_TIMEFRAME
)

logger = logging.getLogger(__name__)

# 국면 종류
REGIME_TRENDING     = "TRENDING"
REGIME_RANGING      = "RANGING"
REGIME_ACCUMULATION = "ACCUMULATION"
REGIME_VOLATILE     = "VOLATILE"
REGIME_UNKNOWN      = "UNKNOWN"


def get_candles(exchange, symbol: str, timeframe: str = None, limit: int = 200) -> pd.DataFrame:
    """
    캔들 데이터 가져오기
    반환: OHLCV DataFrame
    """
    tf = timeframe or CANDLE_TIMEFRAME
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, tf, limit=limit)
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
        df.set_index("timestamp", inplace=True)
        return df
    except Exception as e:
        logger.error(f"{symbol} 캔들 조회 실패: {e}")
        return pd.DataFrame()


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    기술적 지표 계산
    EMA, RSI, MACD, ADX, ATR, 볼린저밴드, 거래량 평균
    """
    if df.empty or len(df) < 50:
        return df

    # 이동평균
    df[f"ema{EMA_SHORT}"]  = ta.ema(df["close"], length=EMA_SHORT)
    df[f"ema{EMA_LONG}"]   = ta.ema(df["close"], length=EMA_LONG)
    df[f"ema{EMA_TREND}"]  = ta.ema(df["close"], length=EMA_TREND)

    # RSI
    df["rsi"] = ta.rsi(df["close"], length=14)

    # MACD
    macd = ta.macd(df["close"], fast=12, slow=26, signal=9)
    if macd is not None:
        df["macd"]        = macd["MACD_12_26_9"]
        df["macd_signal"] = macd["MACDs_12_26_9"]
        df["macd_hist"]   = macd["MACDh_12_26_9"]

    # ADX (추세 강도)
    adx = ta.adx(df["high"], df["low"], df["close"], length=14)
    if adx is not None:
        df["adx"] = adx["ADX_14"]
        df["dmp"] = adx["DMP_14"]   # +DI (상승 방향)
        df["dmn"] = adx["DMN_14"]   # -DI (하락 방향)

    # ATR (변동성)
    df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)
    df["atr_ma"] = df["atr"].rolling(50).mean()

    # 볼린저밴드
    bb = ta.bbands(df["close"], length=20, std=2)
    if bb is not None:
        df["bb_upper"] = bb["BBU_20_2.0"]
        df["bb_lower"] = bb["BBL_20_2.0"]
        df["bb_mid"]   = bb["BBM_20_2.0"]

    # 거래량 평균 (20봉)
    df["vol_ma"] = df["volume"].rolling(20).mean()
    df["vol_ratio"] = df["volume"] / df["vol_ma"]

    return df


def detect_regime(df: pd.DataFrame) -> str:
    """
    현재 시장 국면 감지
    TRENDING / RANGING / ACCUMULATION / VOLATILE / UNKNOWN
    """
    if df.empty or len(df) < 2:
        return REGIME_UNKNOWN

    latest = df.iloc[-1]

    # 필요한 지표가 없으면 UNKNOWN
    required = ["adx", "atr", "atr_ma", "vol_ratio"]
    if any(pd.isna(latest.get(col)) for col in required):
        return REGIME_UNKNOWN

    adx     = latest["adx"]
    atr     = latest["atr"]
    atr_ma  = latest["atr_ma"]
    vol_ratio = latest["vol_ratio"]

    # 1. 고변동성 국면 체크 (가장 먼저)
    if atr_ma > 0 and (atr / atr_ma) >= ATR_VOLATILE_RATIO:
        return REGIME_VOLATILE

    # 2. 추세 국면
    if adx >= ADX_TREND_THRESHOLD:
        return REGIME_TRENDING

    # 3. 매집 국면 (박스권인데 거래량이 터지는 경우)
    if adx < ADX_RANGE_THRESHOLD and vol_ratio >= VOLUME_SPIKE_RATIO:
        return REGIME_ACCUMULATION

    # 4. 박스 국면
    if adx < ADX_RANGE_THRESHOLD:
        return REGIME_RANGING

    return REGIME_UNKNOWN


def generate_signal(df: pd.DataFrame, regime: str) -> dict:
    """
    국면에 맞는 매매 신호 생성
    반환: {"direction": "LONG"/"SHORT"/"NONE", "reason": str, "strength": 0~1}
    """
    no_signal = {"direction": "NONE", "reason": "조건 미충족", "strength": 0}

    if df.empty or len(df) < 2:
        return no_signal

    latest = df.iloc[-1]
    prev   = df.iloc[-2]

    direction = "NONE"
    reason    = ""
    strength  = 0.0

    # ── 추세 국면: EMA 크로스 + MACD 방향 ──────────────────────
    if regime == REGIME_TRENDING:
        ema_s  = latest.get(f"ema{EMA_SHORT}")
        ema_l  = latest.get(f"ema{EMA_LONG}")
        ema_t  = latest.get(f"ema{EMA_TREND}")
        macd   = latest.get("macd")
        macd_s = latest.get("macd_signal")
        dmp    = latest.get("dmp")
        dmn    = latest.get("dmn")
        close  = latest["close"]

        if any(pd.isna(v) for v in [ema_s, ema_l, ema_t, macd, macd_s]):
            return no_signal

        # 롱: EMA 정배열 + MACD 골든크로스 + 가격이 EMA200 위
        if (ema_s > ema_l and macd > macd_s and close > ema_t and dmp > dmn):
            direction = "LONG"
            reason    = f"추세 롱: EMA정배열+MACD골든크로스 ADX={latest.get('adx', 0):.1f}"
            strength  = min((latest.get("adx", 25) - 25) / 25, 1.0)

        # 숏: EMA 역배열 + MACD 데드크로스 + 가격이 EMA200 아래
        elif (ema_s < ema_l and macd < macd_s and close < ema_t and dmn > dmp):
            direction = "SHORT"
            reason    = f"추세 숏: EMA역배열+MACD데드크로스 ADX={latest.get('adx', 0):.1f}"
            strength  = min((latest.get("adx", 25) - 25) / 25, 1.0)

    # ── 박스 국면: RSI 극단값 + 볼린저밴드 ──────────────────────
    elif regime == REGIME_RANGING:
        rsi       = latest.get("rsi")
        bb_upper  = latest.get("bb_upper")
        bb_lower  = latest.get("bb_lower")
        close     = latest["close"]

        if any(pd.isna(v) for v in [rsi, bb_upper, bb_lower]):
            return no_signal

        # 롱: RSI 과매도 + 볼린저 하단 터치
        if rsi <= RSI_OVERSOLD and close <= bb_lower:
            direction = "LONG"
            reason    = f"박스 롱: RSI={rsi:.1f} BB하단 터치"
            strength  = (RSI_OVERSOLD - rsi) / RSI_OVERSOLD

        # 숏: RSI 과매수 + 볼린저 상단 터치
        elif rsi >= RSI_OVERBOUGHT and close >= bb_upper:
            direction = "SHORT"
            reason    = f"박스 숏: RSI={rsi:.1f} BB상단 터치"
            strength  = (rsi - RSI_OVERBOUGHT) / (100 - RSI_OVERBOUGHT)

    # ── 매집 국면: 거래량 급등 + 상승 모멘텀 확인 ──────────────
    elif regime == REGIME_ACCUMULATION:
        vol_ratio = latest.get("vol_ratio", 0)
        rsi       = latest.get("rsi")
        close     = latest["close"]
        prev_close = prev["close"]

        if pd.isna(rsi):
            return no_signal

        # 거래량 급등 + 가격이 슬쩍 오르기 시작 = 세력 매집 후 출발 신호
        if vol_ratio >= VOLUME_SPIKE_RATIO and close > prev_close and rsi < 60:
            direction = "LONG"
            reason    = f"매집 롱: 거래량={vol_ratio:.1f}x RSI={rsi:.1f}"
            strength  = min(vol_ratio / 5, 1.0)

    # ── 고변동성 국면: 신호 없음 (포지션 보류) ──────────────────
    elif regime == REGIME_VOLATILE:
        return {"direction": "NONE", "reason": "고변동성 국면 - 진입 보류", "strength": 0}

    if direction == "NONE":
        return no_signal

    return {
        "direction": direction,
        "reason":    reason,
        "strength":  round(strength, 3),
    }


def analyze(exchange, symbol: str) -> dict:
    """
    단일 코인 전체 분석 (국면 + 신호)
    반환: {"symbol", "regime", "signal", "indicators"}
    """
    df = get_candles(exchange, symbol)
    if df.empty:
        return {"symbol": symbol, "regime": REGIME_UNKNOWN, "signal": {"direction": "NONE"}}

    df     = add_indicators(df)
    regime = detect_regime(df)
    signal = generate_signal(df, regime)

    latest = df.iloc[-1]
    indicators = {
        "price":     latest["close"],
        "rsi":       round(latest.get("rsi", 0), 1),
        "adx":       round(latest.get("adx", 0), 1),
        "macd":      round(latest.get("macd", 0), 4),
        "atr":       round(latest.get("atr", 0), 4),
        "vol_ratio": round(latest.get("vol_ratio", 0), 2),
    }

    logger.info(
        f"{symbol} → 국면: {regime} | "
        f"신호: {signal['direction']} | "
        f"강도: {signal['strength']} | "
        f"{signal['reason']}"
    )

    return {
        "symbol":     symbol,
        "regime":     regime,
        "signal":     signal,
        "indicators": indicators,
    }


if __name__ == "__main__":
    # 단독 실행 테스트
    import sys
    logging.basicConfig(level=logging.INFO)
    exchange = ccxt.gate({
        "apiKey": GATE_API_KEY,
        "secret": GATE_API_SECRET,
        "options": {"defaultType": "swap"},
    })
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC/USDT:USDT"
    result = analyze(exchange, symbol)
    print(f"\n분석 결과: {result}")
