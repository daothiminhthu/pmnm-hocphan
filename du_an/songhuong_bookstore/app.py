import os
import hmac
import secrets
from datetime import datetime, date, timedelta
from functools import wraps
from urllib.parse import urlparse

from flask import Flask, render_template, redirect, url_for, request, session, flash, abort
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_wtf import FlaskForm, CSRFProtect
from flask_wtf.file import FileField, FileAllowed
from werkzeug.datastructures import FileStorage
from wtforms import StringField, TextAreaField, IntegerField, SelectField, RadioField
from wtforms.validators import DataRequired, InputRequired, Length, NumberRange, Optional, Regexp, Email, ValidationError
from sqlalchemy import func, or_, cast, String

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get('SECRET_KEY', 'song-huong-dev-secret'),
    SQLALCHEMY_DATABASE_URI='sqlite:///' + os.path.join(BASE_DIR, 'bookstore.db'),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    MAX_CONTENT_LENGTH=3 * 1024 * 1024,
    UPLOAD_FOLDER=os.path.join(BASE_DIR, 'static', 'uploads'),
)
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

db = SQLAlchemy(app)
migrate = Migrate(app, db)
csrf = CSRFProtect(app)

ADMIN_USER = os.environ.get('ADMIN_USER', 'admin')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', 'admin123')

LOW_STOCK = 5
SHIPPING_FEE = 20000
FREE_SHIPPING_FROM = 200000
MAX_COVER_BYTES = 2 * 1024 * 1024
COVER_EXTENSIONS = ('jpg', 'jpeg', 'png', 'webp')
BOOKS_PER_PAGE = 5
ORDERS_PER_PAGE = 10

PENDING, SHIPPING, DONE, CANCELLED = 'Chờ xác nhận', 'Đang giao', 'Hoàn tất', 'Đã huỷ'
STATUSES = [PENDING, SHIPPING, DONE, CANCELLED]
TRANSITIONS = {PENDING: [SHIPPING, CANCELLED], SHIPPING: [DONE, CANCELLED], DONE: [], CANCELLED: []}
STATUS_CSS = {PENDING: 'pending', SHIPPING: 'shipping', DONE: 'done', CANCELLED: 'cancelled'}
REQUIRED = 'Trường này là bắt buộc.'


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    description = db.Column(db.Text, default='')
    books = db.relationship('Book', back_populates='category')


class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), unique=True, nullable=False)
    author = db.Column(db.String(140), nullable=False)
    publisher = db.Column(db.String(140), default='')
    year = db.Column(db.Integer)
    price = db.Column(db.Integer, nullable=False)
    stock = db.Column(db.Integer, nullable=False, default=0)
    description = db.Column(db.Text, default='')
    cover = db.Column(db.String(255), default='')
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=False)
    category = db.relationship('Category', back_populates='books')
    order_items = db.relationship('OrderItem', back_populates='book')


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_name = db.Column(db.String(140), nullable=False)
    phone = db.Column(db.String(10), nullable=False)
    email = db.Column(db.String(140), default='')
    address = db.Column(db.String(255), nullable=False)
    note = db.Column(db.Text, default='')
    payment = db.Column(db.String(40), nullable=False)
    subtotal = db.Column(db.Integer, nullable=False)
    shipping_fee = db.Column(db.Integer, nullable=False)
    total = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(40), nullable=False, default=PENDING)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    items = db.relationship('OrderItem', back_populates='order', cascade='all, delete-orphan', order_by='OrderItem.id')
    histories = db.relationship('OrderHistory', back_populates='order', cascade='all, delete-orphan', order_by='OrderHistory.id')


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    book_id = db.Column(db.Integer, db.ForeignKey('book.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Integer, nullable=False)
    order = db.relationship('Order', back_populates='items')
    book = db.relationship('Book', back_populates='order_items')

    @property
    def line_total(self):
        return self.unit_price * self.quantity


class OrderHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    status = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    order = db.relationship('Order', back_populates='histories')


class WholeNumberField(IntegerField):
    def process_formdata(self, valuelist):
        try:
            super().process_formdata(valuelist)
        except ValueError:
            raise ValueError('Vui lòng nhập một số nguyên.')


class CheckoutForm(FlaskForm):
    customer_name = StringField('Họ tên', validators=[DataRequired(REQUIRED), Length(max=140)])
    phone = StringField('Số điện thoại', validators=[DataRequired(REQUIRED), Regexp(r'^0\d{9}$', message='Số điện thoại gồm 10 chữ số và bắt đầu bằng 0.')])
    email = StringField('Email', validators=[Optional(), Email('Email không đúng định dạng.'), Length(max=140)])
    address = StringField('Địa chỉ giao hàng', validators=[DataRequired(REQUIRED), Length(max=255)])
    note = TextAreaField('Ghi chú', validators=[Optional(), Length(max=1000)])
    payment = RadioField('Thanh toán', choices=[('Tiền mặt khi nhận hàng', 'Tiền mặt khi nhận hàng'), ('Chuyển khoản', 'Chuyển khoản')],
                         default='Tiền mặt khi nhận hàng', validators=[DataRequired(REQUIRED)])


class BookForm(FlaskForm):
    title = StringField('Tên sách', validators=[DataRequired(REQUIRED), Length(max=180)])
    author = StringField('Tác giả', validators=[DataRequired(REQUIRED), Length(max=140)])
    category_id = SelectField('Danh mục', coerce=int, validators=[InputRequired(REQUIRED)])
    publisher = StringField('Nhà xuất bản', validators=[Optional(), Length(max=140)])
    year = WholeNumberField('Năm xuất bản', validators=[Optional()])
    price = WholeNumberField('Giá (đồng)', validators=[InputRequired(REQUIRED), NumberRange(min=1000, message='Giá tối thiểu là 1.000 đồng.')])
    stock = WholeNumberField('Tồn kho', validators=[InputRequired(REQUIRED), NumberRange(min=0, message='Tồn kho không âm.')])
    description = TextAreaField('Mô tả', validators=[Optional()])
    cover = FileField('Ảnh bìa', validators=[Optional(), FileAllowed(COVER_EXTENSIONS, 'Chỉ chấp nhận JPG, PNG hoặc WEBP.')])

    def validate_year(self, field):
        if field.data is not None and not 1900 <= field.data <= date.today().year:
            raise ValidationError(f'Năm xuất bản từ 1900 đến {date.today().year}.')

    def validate_cover(self, field):
        if isinstance(field.data, FileStorage) and field.data.filename:
            field.data.stream.seek(0, os.SEEK_END)
            size = field.data.stream.tell()
            field.data.stream.seek(0)
            if size > MAX_COVER_BYTES:
                raise ValidationError('Ảnh bìa tối đa 2 MB.')


class CategoryForm(FlaskForm):
    name = StringField('Tên danh mục', validators=[DataRequired(REQUIRED), Length(max=100)])
    description = TextAreaField('Mô tả', validators=[Optional(), Length(max=500)])


@app.template_filter('money')
def money(value):
    return f'{int(value or 0):,}'.replace(',', '.') + ' đ'


@app.template_filter('plain_money')
def plain_money(value):
    return f'{int(value or 0):,}'.replace(',', '.')


@app.template_filter('status_css')
def status_css(value):
    return STATUS_CSS.get(value, 'pending')


@app.context_processor
def inject_globals():
    context = {'cart_count': sum(get_cart().values()), 'STATUSES': STATUSES, 'LOW_STOCK': LOW_STOCK}
    if request.path.startswith('/admin'):
        context['admin_pending'] = db.session.query(func.count(Order.id)).filter(Order.status == PENDING).scalar()
    return context


def get_cart():
    cart = {}
    raw = session.get('cart')
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                if int(value) > 0:
                    cart[str(int(key))] = int(value)
            except (TypeError, ValueError):
                continue
    return cart


def cart_data():
    cart = get_cart()
    if not cart:
        return [], 0
    books = {b.id: b for b in Book.query.filter(Book.id.in_([int(k) for k in cart])).all()}
    rows, subtotal = [], 0
    for key, qty in cart.items():
        book = books.get(int(key))
        if not book:
            continue
        line = book.price * qty
        rows.append({'book': book, 'quantity': qty, 'line_total': line})
        subtotal += line
    return rows, subtotal


def shipping_for(subtotal):
    return 0 if subtotal >= FREE_SHIPPING_FROM else SHIPPING_FEE


def back_url(default_endpoint):
    ref = request.referrer
    if ref and urlparse(ref).netloc == request.host:
        return ref
    return url_for(default_endpoint)


def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get('is_admin'):
            return redirect(url_for('admin_login', next=request.full_path.rstrip('?')))
        return fn(*args, **kwargs)
    return wrapped


def delete_cover(filename):
    if filename:
        try:
            os.remove(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        except OSError:
            pass


def save_cover(file, old=''):
    if not (isinstance(file, FileStorage) and file.filename):
        return old
    ext = file.filename.rsplit('.', 1)[-1].lower()
    filename = f'{secrets.token_hex(16)}.{ext}'
    file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
    delete_cover(old)
    return filename


def search_books(query, q, category_id):
    if q:
        query = query.filter(or_(Book.title.ilike(f'%{q}%'), Book.author.ilike(f'%{q}%')))
    if category_id:
        query = query.filter(Book.category_id == category_id)
    return query


def create_order(info, lines, status=PENDING, created_at=None):
    subtotal = sum(book.price * qty for book, qty in lines)
    shipping = shipping_for(subtotal)
    created_at = created_at or datetime.now()
    order = Order(status=status, created_at=created_at, subtotal=subtotal, shipping_fee=shipping, total=subtotal + shipping, **info)
    db.session.add(order)
    db.session.flush()
    for book, qty in lines:
        db.session.add(OrderItem(order_id=order.id, book_id=book.id, quantity=qty, unit_price=book.price))
        if status != CANCELLED:
            book.stock -= qty
    db.session.add(OrderHistory(order_id=order.id, status=PENDING, created_at=created_at))
    return order


@app.route('/')
def home():
    return redirect(url_for('books'))


@app.route('/books')
def books():
    q = request.args.get('q', '').strip()
    category_id = request.args.get('category', type=int)
    query = search_books(Book.query, q, category_id)
    return render_template('books.html', books=query.order_by(Book.id.desc()).all(),
                           categories=Category.query.order_by(Category.name).all(), q=q, category_id=category_id)


@app.route('/books/<int:book_id>')
def book_detail(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    in_cart = get_cart().get(str(book_id), 0)
    return render_template('book_detail.html', book=book, in_cart=in_cart, max_add=max(book.stock - in_cart, 0))


@app.post('/cart/add/<int:book_id>')
def cart_add(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    qty = request.form.get('quantity', 1, type=int)
    cart = get_cart()
    current = cart.get(str(book_id), 0)
    available = max(book.stock - current, 0)
    if qty < 1 or qty > available:
        if available == 0:
            flash(f'“{book.title}” đã hết hàng hoặc bạn đã chọn tối đa số lượng còn lại.', 'error')
        else:
            flash(f'Số lượng không hợp lệ: chỉ có thể thêm từ 1 đến {available} cuốn “{book.title}”.', 'error')
    else:
        cart[str(book_id)] = current + qty
        session['cart'] = cart
        flash(f'Đã thêm {qty} × {book.title} vào giỏ hàng.', 'success')
    return redirect(back_url('books'))


@app.route('/cart')
def cart():
    rows, subtotal = cart_data()
    return render_template('cart.html', rows=rows, subtotal=subtotal)


@app.post('/cart/update/<int:book_id>')
def cart_update(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    qty = request.form.get('quantity', type=int)
    cart = get_cart()
    if str(book_id) not in cart:
        flash('Sách này không có trong giỏ hàng.', 'error')
    elif qty is None or qty < 0 or qty > book.stock:
        flash(f'Số lượng không hợp lệ. “{book.title}” hiện còn {book.stock} cuốn.', 'error')
    elif qty == 0:
        cart.pop(str(book_id))
        flash(f'Đã bỏ “{book.title}” khỏi giỏ hàng.', 'success')
    else:
        cart[str(book_id)] = qty
    session['cart'] = cart
    return redirect(url_for('cart'))


@app.post('/cart/remove/<int:book_id>')
def cart_remove(book_id):
    cart = get_cart()
    if cart.pop(str(book_id), None) is not None:
        flash('Đã xoá sách khỏi giỏ hàng.', 'success')
    session['cart'] = cart
    return redirect(url_for('cart'))


@app.post('/cart/clear')
def cart_clear():
    session['cart'] = {}
    flash('Đã xoá toàn bộ giỏ hàng.', 'success')
    return redirect(url_for('cart'))


@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    rows, subtotal = cart_data()
    if not rows:
        flash('Giỏ hàng đang trống. Hãy chọn sách trước khi đặt hàng.', 'error')
        return redirect(url_for('cart'))
    form = CheckoutForm()
    shipping = shipping_for(subtotal)
    if form.validate_on_submit():
        short = [f'{r["book"].title} (còn {r["book"].stock})' for r in rows if r['book'].stock < r['quantity']]
        if short:
            flash('Không đủ tồn kho cho: ' + '; '.join(short) + '. Vui lòng điều chỉnh giỏ hàng.', 'error')
            return redirect(url_for('cart'))
        info = dict(customer_name=form.customer_name.data.strip(), phone=form.phone.data, email=(form.email.data or '').strip(),
                    address=form.address.data.strip(), note=(form.note.data or '').strip(), payment=form.payment.data)
        order = create_order(info, [(r['book'], r['quantity']) for r in rows])
        db.session.commit()
        session['cart'] = {}
        session['last_order'] = order.id
        return redirect(url_for('order_success', order_id=order.id))
    return render_template('checkout.html', form=form, rows=rows, subtotal=subtotal, shipping=shipping, total=subtotal + shipping)


@app.route('/orders/<int:order_id>')
def order_success(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    if session.get('last_order') != order_id and not session.get('is_admin'):
        abort(404)
    return render_template('order_success.html', order=order)


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        user, password = request.form.get('username', ''), request.form.get('password', '')
        if hmac.compare_digest(user, ADMIN_USER) and hmac.compare_digest(password, ADMIN_PASSWORD):
            session['is_admin'] = True
            target = request.args.get('next', '')
            return redirect(target if target.startswith('/admin') and not target.startswith('//') else url_for('admin_dashboard'))
        flash('Tên đăng nhập hoặc mật khẩu không chính xác.', 'error')
    return render_template('admin/login.html')


@app.get('/admin/logout')
def admin_logout():
    session.pop('is_admin', None)
    return redirect(url_for('books'))


@app.route('/admin')
@admin_required
def admin_dashboard():
    now = datetime.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    book_count = db.session.query(func.count(Book.id)).scalar()
    pending = db.session.query(func.count(Order.id)).filter(Order.status == PENDING).scalar()
    revenue = db.session.query(func.coalesce(func.sum(Order.total), 0)).filter(Order.status == DONE, Order.created_at >= month_start).scalar()
    low_count = db.session.query(func.count(Book.id)).filter(Book.stock <= LOW_STOCK).scalar()
    low_books = Book.query.filter(Book.stock <= LOW_STOCK).order_by(Book.stock, Book.title).all()
    latest = Order.query.order_by(Order.created_at.desc(), Order.id.desc()).limit(5).all()

    first_day = date.today() - timedelta(days=6)
    day = func.date(Order.created_at)
    sums = dict(db.session.query(day, func.sum(Order.total)).filter(Order.status == DONE, day >= first_day.isoformat()).group_by(day).all())
    chart = [{'label': d.strftime('%d/%m'), 'value': int(sums.get(d.isoformat(), 0))}
             for d in (first_day + timedelta(days=i) for i in range(7))]
    peak = max((c['value'] for c in chart), default=0) or 1
    for c in chart:
        c['pct'] = max(round(c['value'] * 100 / peak), 4) if c['value'] else 3
    return render_template('admin/dashboard.html', book_count=book_count, pending=pending, revenue=revenue, low_count=low_count,
                           low_books=low_books, latest=latest, chart=chart, month=now.month)


@app.route('/admin/books')
@admin_required
def admin_books():
    q = request.args.get('q', '').strip()
    category_id = request.args.get('category', type=int)
    stock_filter = request.args.get('stock', '')
    query = search_books(Book.query, q, category_id)
    if stock_filter == 'available':
        query = query.filter(Book.stock > 0)
    elif stock_filter == 'low':
        query = query.filter(Book.stock <= LOW_STOCK)
    elif stock_filter == 'out':
        query = query.filter(Book.stock == 0)
    page = request.args.get('page', 1, type=int)
    pagination = query.order_by(Book.created_at.desc(), Book.id.desc()).paginate(page=page, per_page=BOOKS_PER_PAGE, error_out=False)
    args = {k: v for k, v in (('q', q), ('category', category_id), ('stock', stock_filter)) if v}
    return render_template('admin/books.html', pagination=pagination, categories=Category.query.order_by(Category.name).all(),
                           q=q, category_id=category_id, stock_filter=stock_filter, args=args)


@app.route('/admin/books/new', methods=['GET', 'POST'])
@app.route('/admin/books/<int:book_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_book_form(book_id=None):
    book = (db.session.get(Book, book_id) or abort(404)) if book_id else None
    form = BookForm(obj=book)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.order_by(Category.name).all()]
    if not form.category_id.choices:
        flash('Hãy tạo danh mục trước khi thêm sách.', 'error')
        return redirect(url_for('admin_categories'))
    if form.validate_on_submit():
        title = form.title.data.strip()
        duplicate = Book.query.filter(func.lower(Book.title) == title.lower())
        if book:
            duplicate = duplicate.filter(Book.id != book.id)
        if duplicate.first():
            form.title.errors.append('Tên sách đã tồn tại.')
        else:
            book = book or Book()
            book.title, book.author = title, form.author.data.strip()
            book.category_id = form.category_id.data
            book.publisher = (form.publisher.data or '').strip()
            book.year, book.price, book.stock = form.year.data, form.price.data, form.stock.data
            book.description = (form.description.data or '').strip()
            book.cover = save_cover(form.cover.data, book.cover or '')
            db.session.add(book)
            db.session.commit()
            flash('Đã lưu thông tin sách.', 'success')
            return redirect(url_for('admin_books'))
    return render_template('admin/book_form.html', form=form, book=book)


@app.post('/admin/books/<int:book_id>/delete')
@admin_required
def admin_book_delete(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    if book.order_items:
        flash(f'Không thể xoá “{book.title}”: sách đã có trong đơn hàng.', 'error')
    else:
        delete_cover(book.cover)
        db.session.delete(book)
        db.session.commit()
        flash('Đã xoá sách.', 'success')
    return redirect(request.referrer if request.referrer and urlparse(request.referrer).netloc == request.host else url_for('admin_books'))


def category_rows():
    return (db.session.query(Category, func.count(Book.id)).outerjoin(Book, Book.category_id == Category.id)
            .group_by(Category.id).order_by(Category.name).all())


def name_taken(name, ignore_id=None):
    query = Category.query.filter(func.lower(Category.name) == name.lower())
    if ignore_id:
        query = query.filter(Category.id != ignore_id)
    return query.first() is not None


@app.route('/admin/categories', methods=['GET', 'POST'])
@admin_required
def admin_categories():
    form = CategoryForm()
    if form.validate_on_submit():
        name = form.name.data.strip()
        if name_taken(name):
            form.name.errors.append('Danh mục đã tồn tại.')
        else:
            db.session.add(Category(name=name, description=(form.description.data or '').strip()))
            db.session.commit()
            flash('Đã thêm danh mục.', 'success')
            return redirect(url_for('admin_categories'))
    return render_template('admin/categories.html', form=form, categories=category_rows(), editing=None)


@app.route('/admin/categories/<int:category_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_category_edit(category_id):
    category = db.session.get(Category, category_id) or abort(404)
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        name = form.name.data.strip()
        if name_taken(name, category.id):
            form.name.errors.append('Danh mục đã tồn tại.')
        else:
            category.name, category.description = name, (form.description.data or '').strip()
            db.session.commit()
            flash('Đã cập nhật danh mục.', 'success')
            return redirect(url_for('admin_categories'))
    return render_template('admin/categories.html', form=form, categories=category_rows(), editing=category)


@app.post('/admin/categories/<int:category_id>/delete')
@admin_required
def admin_category_delete(category_id):
    category = db.session.get(Category, category_id) or abort(404)
    count = len(category.books)
    if count:
        flash(f'Không thể xoá “{category.name}”: còn {count} sách.', 'error')
    else:
        db.session.delete(category)
        db.session.commit()
        flash('Đã xoá danh mục.', 'success')
    return redirect(url_for('admin_categories'))


@app.route('/admin/orders')
@admin_required
def admin_orders():
    status = request.args.get('status', '')
    status = status if status in STATUSES else ''
    q = request.args.get('q', '').strip()
    counts = dict(db.session.query(Order.status, func.count(Order.id)).group_by(Order.status).all())
    query = Order.query
    if status:
        query = query.filter(Order.status == status)
    if q:
        term = f'%{q.lstrip("#")}%'
        query = query.filter(or_(Order.customer_name.ilike(term), Order.phone.like(term), cast(Order.id, String).like(term)))
    order_count, total_value = query.with_entities(func.count(Order.id), func.coalesce(func.sum(Order.total), 0)).one()
    page = request.args.get('page', 1, type=int)
    pagination = query.order_by(Order.created_at.desc(), Order.id.desc()).paginate(page=page, per_page=ORDERS_PER_PAGE, error_out=False)
    args = {k: v for k, v in (('status', status), ('q', q)) if v}
    return render_template('admin/orders.html', pagination=pagination, status=status, q=q, counts=counts,
                           order_count=order_count, total_value=total_value, args=args)


@app.route('/admin/orders/<int:order_id>', methods=['GET', 'POST'])
@admin_required
def admin_order_detail(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    allowed = TRANSITIONS.get(order.status, [])
    if request.method == 'POST':
        new_status = request.form.get('status')
        if new_status not in allowed:
            flash('Trạng thái chuyển đổi không hợp lệ.', 'error')
        else:
            if new_status == CANCELLED:
                for item in order.items:
                    item.book.stock += item.quantity
            order.status = new_status
            db.session.add(OrderHistory(order_id=order.id, status=new_status))
            db.session.commit()
            flash(f'Đơn #{order.id} đã chuyển sang “{new_status}”.' + (' Tồn kho đã được hoàn lại.' if new_status == CANCELLED else ''), 'success')
        return redirect(url_for('admin_order_detail', order_id=order.id))
    return render_template('admin/order_detail.html', order=order, allowed=allowed, forward=[s for s in allowed if s != CANCELLED],
                           can_cancel=CANCELLED in allowed)


@app.errorhandler(404)
def not_found(_):
    return render_template('404.html'), 404


@app.errorhandler(413)
def too_large(_):
    flash('Tệp tải lên quá lớn. Ảnh bìa tối đa 2 MB.', 'error')
    return redirect(request.referrer or url_for('admin_books'))


CATEGORIES = ['Lập trình', 'Cơ sở dữ liệu', 'Công cụ', 'Mạng', 'Kỹ năng lập trình', 'Thiết kế']

SAMPLE_BOOKS = [
    ('Lập trình Python cơ bản', 'Nguyễn Văn A', 'NXB Đại học Huế', 2024, 95000, 30, 0,
     'Giáo trình nhập môn Python dành cho người mới bắt đầu: biến, cấu trúc điều khiển, hàm, tệp và lập trình hướng đối tượng cơ bản.'),
    ('Giáo trình Flask', 'Miguel Grinberg', 'O’Reilly', 2023, 120000, 20, 0,
     'Xây dựng ứng dụng web hoàn chỉnh với Flask: route, template Jinja2, biểu mẫu, cơ sở dữ liệu và triển khai.'),
    ('Cơ sở dữ liệu', 'Trần Văn B', 'NXB Giáo dục', 2022, 85000, 0, 1,
     'Những kiến thức nền tảng về mô hình quan hệ, chuẩn hoá, SQL và thiết kế cơ sở dữ liệu.'),
    ('Pro Git', 'Scott Chacon', 'Apress', 2021, 150000, 15, 2,
     'Tài liệu thực hành Git: nhánh, hợp nhất, làm việc nhóm với GitHub và quy trình quản lý mã nguồn.'),
    ('Mạng máy tính', 'Lê Văn C', 'NXB Bách khoa', 2023, 110000, 12, 3,
     'Kiến thức cơ bản về mô hình OSI, TCP/IP, định tuyến, chuyển mạch và các giao thức ứng dụng.'),
    ('Clean Code', 'Robert C. Martin', 'Prentice Hall', 2008, 180000, 5, 4,
     'Nguyên tắc viết mã nguồn sạch, dễ đọc và dễ bảo trì, kèm nhiều ví dụ refactor thực tế.'),
]

# (họ tên, điện thoại, địa chỉ, thanh toán, ghi chú, trạng thái, số ngày trước, giờ, [(chỉ số sách, số lượng)])
DEMO_ORDERS = [
    ('Nguyễn Thị Hoa', '0905111222', '45 Hùng Vương, phường Phú Nhuận, Huế', 'Chuyển khoản', '', DONE, 6, 9, [(3, 2)]),
    ('Phạm Minh Dũng', '0934222333', '8 Lý Thường Kiệt, phường Vĩnh Ninh, Huế', 'Tiền mặt khi nhận hàng', '', DONE, 6, 15, [(0, 1)]),
    ('Lê Hoàng Cường', '0977333444', '102 Nguyễn Huệ, phường Phú Hội, Huế', 'Chuyển khoản', 'Gói quà giúp mình', DONE, 5, 10, [(5, 1), (4, 1)]),
    ('Đặng Thu Trang', '0912444555', '23 Trần Hưng Đạo, phường Phú Hoà, Huế', 'Tiền mặt khi nhận hàng', '', DONE, 4, 14, [(1, 2)]),
    ('Võ Quốc Khánh', '0901234567', '77 Bạch Đằng, phường Thuận Hoà, Huế', 'Tiền mặt khi nhận hàng', '', PENDING, 3, 11, [(0, 1), (1, 1)]),
    ('Trần Thị Bình', '0988555666', '5 Phan Chu Trinh, phường Phú Hội, Huế', 'Chuyển khoản', '', DONE, 3, 16, [(4, 1)]),
    ('Bùi Anh Tuấn', '0969666777', '19 Ngô Quyền, phường Vĩnh Ninh, Huế', 'Tiền mặt khi nhận hàng', 'Gọi trước khi giao', SHIPPING, 2, 9, [(5, 1)]),
    ('Hoàng Thu Hà', '0987654321', '31 Hà Nội, phường Vĩnh Ninh, Huế', 'Tiền mặt khi nhận hàng', '', PENDING, 2, 17, [(3, 2)]),
    ('Lương Gia Bảo', '0933777888', '60 Điện Biên Phủ, phường Trường An, Huế', 'Chuyển khoản', '', CANCELLED, 1, 10, [(0, 1)]),
    ('Ngô Mỹ Linh', '0918888999', '14 Nguyễn Sinh Cung, phường An Cựu, Huế', 'Tiền mặt khi nhận hàng', '', DONE, 1, 14, [(5, 1)]),
    ('Trần Quang Vinh', '0975999000', '88 Lê Duẩn, phường Thuận Hoà, Huế', 'Tiền mặt khi nhận hàng', '', SHIPPING, 0, 8, [(1, 1), (4, 1)]),
    ('Nguyễn Văn An', '0912345678', '12 Lê Lợi, phường Thuận Hoá, Huế', 'Tiền mặt khi nhận hàng', 'Giao giờ hành chính', PENDING, 0, 9, [(0, 2), (1, 1), (3, 1)]),
]


def seed(demo=True):
    db.create_all()
    if Category.query.count():
        return
    categories = [Category(name=name) for name in CATEGORIES]
    db.session.add_all(categories)
    db.session.flush()
    books = []
    for title, author, publisher, year, price, stock, cat, desc in SAMPLE_BOOKS:
        book = Book(title=title, author=author, publisher=publisher, year=year, price=price, stock=stock,
                    description=desc, category_id=categories[cat].id)
        db.session.add(book)
        books.append(book)
    db.session.flush()
    if demo:
        now = datetime.now()
        for name, phone, address, payment, note, status, days, hour, items in DEMO_ORDERS:
            placed = min((now - timedelta(days=days)).replace(hour=hour, minute=15, second=0, microsecond=0), now)
            info = dict(customer_name=name, phone=phone, email='', address=address, note=note, payment=payment)
            order = create_order(info, [(books[i], qty) for i, qty in items], status=status, created_at=placed)
            steps = {SHIPPING: [SHIPPING], DONE: [SHIPPING, DONE], CANCELLED: [CANCELLED]}.get(status, [])
            for n, step in enumerate(steps, start=1):
                db.session.add(OrderHistory(order_id=order.id, status=step, created_at=min(placed + timedelta(hours=4 * n), now)))
    db.session.commit()


@app.cli.command('init-db')
def init_db():
    seed()
    print('Database initialized.')


if __name__ == '__main__':
    with app.app_context():
        seed()
    app.run(debug=True)
