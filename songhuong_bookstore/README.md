# Nhà sách Sông Hương

Flask · SQLAlchemy · Flask-Migrate · Flask-WTF · Bootstrap 5

## Chạy ứng dụng

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
flask db upgrade     # tạo bảng từ thư mục migrations
flask init-db        # dữ liệu mẫu: danh mục, sách, 12 đơn hàng
flask run --debug
```

Hoặc chạy nhanh: `python app.py` (tự tạo bảng và dữ liệu mẫu nếu CSDL trống).

- Trang bán hàng: http://127.0.0.1:5000/books
- Trang quản trị: http://127.0.0.1:5000/admin (tài khoản `admin` / `admin123`, đổi bằng biến môi trường `ADMIN_USER`, `ADMIN_PASSWORD`)

Xoá `bookstore.db` rồi chạy lại để đưa dữ liệu về ban đầu.
