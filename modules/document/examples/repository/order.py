"""합성 주문 생성 예제. 외부 서비스·DB 접근은 없다."""


def create_order(customer_id: str, prices: list[int]) -> dict:
    """고객과 가격 목록을 검사하고 대기 상태의 주문을 반환한다."""
    if not customer_id:
        raise ValueError("customer_id is required")
    if not prices or any(price < 0 for price in prices):
        raise ValueError("non-negative prices are required")
    return {"customer_id": customer_id, "total": sum(prices), "status": "pending"}
