# Order risk policy (evaluate top-down, first match wins)
1. risk > 70 -> reject
2. amount > 10000 and country not in {US, CA} -> manual_review
3. amount > 10000 and prior_chargebacks >= 2 -> reject
4. amount > 10000 -> auto_approve
5. prior_chargebacks >= 3 -> reject
6. vip == true and risk <= 40 and amount <= 5000 -> instant
7. otherwise -> auto_approve
