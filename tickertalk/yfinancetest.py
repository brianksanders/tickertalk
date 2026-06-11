import yfinance as yf

ticker_symbol = input("Enter ticker: ")
ticker = yf.Ticker(ticker_symbol)
print(ticker.info.get('marketCap', 'Not available'))