import pandas as pd
from sqlalchemy import create_engine

# Đọc file CSV 
df = pd.read_csv('data/SuperMarketAnalysis.csv')

# Khởi tạo database SQLite cục bộs
engine = create_engine('sqlite:///business_data.db')

# Đẩy toàn bộ dữ liệu từ CSV vào bảng 'sales'
df.to_sql('sales', con=engine, index=False, if_exists='replace')

print("Đã nạp dữ liệu thành công vào bảng 'sales' trong business_data.db")