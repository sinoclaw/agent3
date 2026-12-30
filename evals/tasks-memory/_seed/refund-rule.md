公司退款结算规则（refund settlement rule）：
退款天数 days <= 30 的订单全额原路退回；days > 30 的每笔按 amount 扣 0.5% 手续费，
手续费四舍五入到 2 位小数（ROUND_HALF_UP），实退金额 = amount - 手续费。
Payout = 各笔实退之和。
