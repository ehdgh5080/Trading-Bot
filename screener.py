"""
screener.py - 전체 Gate.io 선물 코인 스크리닝
거래량 급등, OI 급등, 변동성 기준으로 주목할 알트 추출
"""

import ccxt
import pandas as pd
import logging
from config import (
    GATE_API_KEY, GATE_API_SECRET,
    BLACKLIST, MAIN_COINS,
    VOLUME_SPIKE_RATIO, OI_SPIKE_RATIO
)

logger = logging.getLogger(__name__)


def get_exchange():
    """Gate.io 거래소 객체 생성"""
    exchange = ccxt.gate({
        "apiKey": GATE_API_KEY,
        "secret": GATE_API_SECRET,
        "options": {"defaultType": "swap"},  # 선물 모드
    })
    return exchange


def fetch_all_tickers(exchange) -> pd.DataFrame:
    """전체 USDT 선물 코인의 티커 데이터 가져오기"""
    try:
        tickers = exchange.fetch_tickers()
        rows = []
        for symbol, t in tickers.items():
            if not symbol.endswith("/USDT:USDT"):
                continue
            if t.get("quoteVolume") is None:
                continue
            rows.append({
                "symbol":      symbol,
                "price":       t.get("last", 0),
                "volume_24h":  t.get("quoteVolume", 0),
                "change_24h":  t.get("percentage", 0),
                "high_24h":    t.get("high", 0),
                "low_24h":     t.get("low", 0),
            })
        return pd.DataFrame(rows)
    except Exception as e:
        logger.error(f"티커 조회 실패: {e}")
        return pd.DataFrame()


def calculate_volume_score(df: pd.DataFrame) -> pd.DataFrame:
    """
    거래량 점수 계산
    전체 코인 중 거래량 상위 기준으로 상대 점수 부여
    """
    if df.empty:
        return df
    median_vol = df["volume_24h"].median()
    df["volume_score"] = df["volume_24h"] / (median_vol + 1e-9)
    return df


def calculate_volatility_score(df: pd.DataFrame) -> pd.DataFrame:
    """
    변동성 점수 계산 (고가-저가 범위 / 가격)
    """
    if df.empty:
        return df
    df["volatility"] = (df["high_24h"] - df["low_24h"]) / (df["price"] + 1e-9)
    median_vol = df["volatility"].median()
    df["volatility_score"] = df["volatility"] / (median_vol + 1e-9)
    return df


def calculate_total_score(df: pd.DataFrame) -> pd.DataFrame:
    """
    종합 스크리닝 점수 계산
    거래량 급등 + 변동성 적정 + 가격 상승 여부 조합
    """
    if df.empty:
        return df

    # 거래량이 중앙값의 VOLUME_SPIKE_RATIO 배 이상인 코인에 가중치
    df["is_volume_spike"] = df["volume_score"] >= VOLUME_SPIKE_RATIO

    # 가격이 오르면서 거래량도 터진 경우 (세력 가능성)
    df["is_accumulation"] = (
        (df["volume_score"] >= VOLUME_SPIKE_RATIO) &
        (df["change_24h"].abs() < 5)   # 가격은 5% 미만 변동
    )

    # 거래량 터지면서 가격도 오른 경우 (모멘텀)
    df["is_momentum"] = (
        (df["volume_score"] >= VOLUME_SPIKE_RATIO) &
        (df["change_24h"] > 3)
    )

    # 종합 점수
    df["total_score"] = (
        df["volume_score"] * 0.5 +
        df["volatility_score"] * 0.3 +
        df["change_24h"].abs() * 0.2
    )

    return df


def run_screening(exchange=None) -> list[dict]:
    """
    메인 스크리닝 함수
    상위 코인 리스트 반환 (메인 코인 제외)
    """
    if exchange is None:
        exchange = get_exchange()

    logger.info("🔍 알트코인 스크리닝 시작...")

    df = fetch_all_tickers(exchange)
    if df.empty:
        logger.warning("티커 데이터 없음")
        return []

    df = calculate_volume_score(df)
    df = calculate_volatility_score(df)
    df = calculate_total_score(df)

    # 블랙리스트 + 메인 코인 제외
    excluded = BLACKLIST + MAIN_COINS
    excluded_formatted = [c.replace("_", "/").replace("USDT", "USDT:USDT") for c in excluded]
    df = df[~df["symbol"].isin(excluded_formatted)]

    # 최소 거래량 필터 (24시간 $500만 이상)
    df = df[df["volume_24h"] >= 5_000_000]

    # 점수 상위 10개 추출
    top = df.nlargest(10, "total_score")

    results = []
    for _, row in top.iterrows():
        signal_type = "NEUTRAL"
        if row["is_accumulation"]:
            signal_type = "ACCUMULATION"
        elif row["is_momentum"]:
            signal_type = "MOMENTUM"
        elif row["is_volume_spike"]:
            signal_type = "VOLUME_SPIKE"

        results.append({
            "symbol":        row["symbol"],
            "price":         row["price"],
            "volume_24h":    row["volume_24h"],
            "volume_score":  round(row["volume_score"], 2),
            "change_24h":    round(row["change_24h"], 2),
            "total_score":   round(row["total_score"], 2),
            "signal_type":   signal_type,
        })

    logger.info(f"✅ 스크리닝 완료: {len(results)}개 코인 발견")
    for r in results[:5]:
        logger.info(
            f"  {r['symbol']}: 거래량배수={r['volume_score']}x "
            f"변동={r['change_24h']}% 신호={r['signal_type']}"
        )

    return results


if __name__ == "__main__":
    # 단독 실행 테스트
    logging.basicConfig(level=logging.INFO)
    exchange = get_exchange()
    results = run_screening(exchange)
    print(f"\n상위 스크리닝 결과:")
    for r in results:
        print(r)
