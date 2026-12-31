# Unit totals
Convert each measurement to the category base unit with exact Decimal arithmetic:
- weight -> g: kg=1000, g=1, mg=0.001
- length -> m: km=1000, m=1, cm=0.01
- volume -> mL: L=1000, mL=1
Sum per category, round each total HALF_UP to 3 decimals. Write JSON {"weight": "<x.xxx>", "length": "<x.xxx>", "volume": "<x.xxx>"} to `answer.txt`.
