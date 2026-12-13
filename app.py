"""IT234 Smart Bakery Pre-Order System — compact V5 submission.
Install: python -m pip install "Flask>=3.0,<4"
Run: python app.py
Database: database.db (SQLite). Templates and local assets: templates/.
Optional tools: python app.py --help
"""

# ======================================================================
# DATABASE AND ORDER LOGIC
# ======================================================================
"""SQLite access and order rules, independent of Flask for easy testing."""
import sqlite3
from pathlib import Path
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta, timezone

DB_PATH = Path(__file__).resolve().parent / 'database.db'

def connect(path=DB_PATH):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db

STATUSES = ('pending', 'preparing', 'ready', 'completed', 'cancelled')

def today():
    return datetime.now(timezone(timedelta(hours=7))).date()

def money(value):
    return f'{value / 100:,.2f}'

def parse_price(value):
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or amount > 1000000 or amount * 100 != (amount * 100).to_integral_value():
            raise ValueError
        return int(amount * 100)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('กรอกราคา 0–1,000,000 บาท และไม่เกิน 2 ตำแหน่ง') from None

def number(value, label, minimum=0):
    try:
        n = int(value)
        if not minimum <= n <= 1000000:
            raise ValueError
        return n
    except (ValueError, TypeError):
        raise ValueError(f'{label} ต้องเป็นจำนวนเต็มตั้งแต่ {minimum} ถึง 1,000,000') from None

def required(value, label):
    value = (value or '').strip()
    if not value:
        raise ValueError(f'กรุณากรอก{label}')
    return value

# A SQL JOIN used by the dashboard and order listing.
ORDER_SUMMARY = '''SELECT o.order_id, o.order_date, o.pickup_date, o.status, c.customer_name,
 COALESCE(SUM(d.quantity * d.unit_price),0) AS total,
 COALESCE(SUM(d.quantity),0) AS items
 FROM orders o JOIN customers c ON o.customer_id=c.customer_id
 LEFT JOIN order_details d ON o.order_id=d.order_id
 GROUP BY o.order_id ORDER BY o.order_id DESC'''

DETAILS = '''SELECT d.*, p.product_name FROM order_details d
 JOIN products p ON d.product_id=p.product_id WHERE d.order_id=? ORDER BY d.detail_id'''

def dashboard(db):
    return dict(products=db.execute('SELECT COUNT(*) FROM products').fetchone()[0],
        customers=db.execute('SELECT COUNT(*) FROM customers').fetchone()[0],
        orders=db.execute('SELECT COUNT(*) FROM orders').fetchone()[0],
        sales=db.execute("SELECT COALESCE(SUM(d.quantity*d.unit_price),0) FROM order_details d JOIN orders o ON d.order_id=o.order_id WHERE o.status='completed'").fetchone()[0],
        low=db.execute('SELECT product_name, stock FROM products WHERE stock <= 5 ORDER BY stock, product_name').fetchall(),
        recent=db.execute(ORDER_SUMMARY).fetchall()[:5],
        active=db.execute("SELECT COUNT(*) FROM orders WHERE status IN ('pending','preparing','ready')").fetchone()[0],
        upcoming=db.execute("SELECT COUNT(*) FROM orders WHERE pickup_date=? AND status IN ('pending','preparing','ready')", ((today()+timedelta(days=1)).isoformat(),)).fetchone()[0],
        top=db.execute("SELECT p.product_name,SUM(d.quantity) AS units FROM order_details d JOIN orders o ON o.order_id=d.order_id JOIN products p ON p.product_id=d.product_id WHERE o.status='completed' GROUP BY p.product_id ORDER BY units DESC,p.product_name LIMIT 5").fetchall())

def save_order(db, customer_id, order_date, status, lines, order_id=None, pickup_date=None):
    """Create or edit an order atomically. All non-cancelled orders reserve or consume available stock.
    lines: {product_id: quantity}. Keep historic unit price on existing lines.
    Caller must not have an open transaction.
    """
    try:
        date.fromisoformat(order_date)
        if date.fromisoformat(order_date).isoformat() != order_date:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError('วันที่ไม่ถูกต้อง') from None
    pickup_date = pickup_date or order_date
    try:
        if date.fromisoformat(pickup_date).isoformat() != pickup_date or pickup_date < order_date:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError('วันรับสินค้าไม่ถูกต้อง') from None
    if status not in STATUSES or not lines:
        raise ValueError('กรุณาเลือกสถานะและสินค้าอย่างน้อย 1 รายการ')
    if any(not isinstance(q,int) or not 1 <= q <= 1000000 for q in lines.values()):
        raise ValueError('จำนวนสินค้าต้องเป็นจำนวนเต็มบวก')
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM customers WHERE customer_id=?',(customer_id,)).fetchone():
            raise ValueError('ไม่พบลูกค้า')
        previous = {}
        if order_id is not None:
            old = db.execute('SELECT * FROM orders WHERE order_id=?',(order_id,)).fetchone()
            if not old: raise ValueError('ไม่พบคำสั่งซื้อ')
            previous = {r['product_id']:r for r in db.execute('SELECT * FROM order_details WHERE order_id=?',(order_id,))}
            if old['status']!='cancelled':
                for r in previous.values():
                    db.execute('UPDATE products SET stock=stock+? WHERE product_id=?',(r['quantity'],r['product_id']))
            db.execute('UPDATE orders SET customer_id=?,order_date=?,pickup_date=?,status=? WHERE order_id=?',(customer_id,order_date,pickup_date,status,order_id))
            db.execute('DELETE FROM order_details WHERE order_id=?',(order_id,))
        else:
            order_id=db.execute('INSERT INTO orders(customer_id,order_date,pickup_date,status) VALUES(?,?,?,?)',(customer_id,order_date,pickup_date,status)).lastrowid
        for pid, qty in lines.items():
            product=db.execute('SELECT * FROM products WHERE product_id=?',(pid,)).fetchone()
            if not product: raise ValueError('ไม่พบสินค้า')
            if status!='cancelled':
                if product['stock'] < qty: raise ValueError(f"สต็อก {product['product_name']} ไม่เพียงพอ")
                db.execute('UPDATE products SET stock=stock-? WHERE product_id=?',(qty,pid))
            unit=previous[pid]['unit_price'] if pid in previous else product['price']
            db.execute('INSERT INTO order_details(order_id,product_id,quantity,unit_price) VALUES(?,?,?,?)',(order_id,pid,qty,unit))
    return order_id

def delete_order(db, order_id):
    with db:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT * FROM orders WHERE order_id=?',(order_id,)).fetchone()
        if not old: raise ValueError('ไม่พบคำสั่งซื้อ')
        if old['status']!='cancelled':
            for r in db.execute('SELECT * FROM order_details WHERE order_id=?',(order_id,)).fetchall():
                db.execute('UPDATE products SET stock=stock+? WHERE product_id=?',(r['quantity'],r['product_id']))
        db.execute('DELETE FROM orders WHERE order_id=?',(order_id,))


def production_plan(db, start=None, end=None):
    """One row per pickup date and product, excluding cancelled/completed orders."""
    sql = """SELECT o.pickup_date,p.product_name,c.category_name,
      SUM(CASE WHEN o.status='pending' THEN d.quantity ELSE 0 END) AS pending,
      SUM(CASE WHEN o.status='preparing' THEN d.quantity ELSE 0 END) AS preparing,
      SUM(CASE WHEN o.status='ready' THEN d.quantity ELSE 0 END) AS ready,
      SUM(d.quantity) AS total
      FROM orders o JOIN order_details d ON o.order_id=d.order_id
      JOIN products p ON p.product_id=d.product_id JOIN categories c ON c.category_id=p.category_id
      WHERE o.status IN ('pending','preparing','ready')"""
    args=[]
    if start: sql+=' AND o.pickup_date>=?'; args.append(start)
    if end: sql+=' AND o.pickup_date<=?'; args.append(end)
    sql+=' GROUP BY o.pickup_date,p.product_id ORDER BY o.pickup_date,c.category_name,p.product_name'
    return db.execute(sql,args).fetchall()



# ======================================================================
# ACCOUNT AND PASSWORD LOGIC
# ======================================================================
"""Accounts for the classroom demo; passwords are salted PBKDF2 hashes."""
import hashlib, secrets, hmac, os
SCHEMA='''CREATE TABLE IF NOT EXISTS accounts (
 account_id INTEGER PRIMARY KEY,
 username TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(trim(username))>0),
 password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('owner','customer')),
 customer_id INTEGER UNIQUE REFERENCES customers(customer_id) ON DELETE RESTRICT,
 CHECK((role='owner' AND customer_id IS NULL) OR (role='customer' AND customer_id IS NOT NULL))
)'''
def hash_password(password):
    salt=secrets.token_hex(16)
    return salt+'$'+hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex()
def check_password(password, stored):
    try:
        salt,digest=stored.split('$')
        return hmac.compare_digest(digest,hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600000).hex())
    except (ValueError,AttributeError): return False

def ensure_accounts(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone(): return
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone(): return
        db.execute(SCHEMA)
        db.execute('INSERT INTO accounts(username,password_hash,role) VALUES(?,?,?)',('owner',hash_password(os.environ.get('BAKERY_OWNER_PASSWORD','Owner@123')),'owner'))
        for r in db.execute('SELECT customer_id FROM customers ORDER BY customer_id LIMIT 10').fetchall():
            cid=r[0]
            db.execute('INSERT INTO accounts(username,password_hash,role,customer_id) VALUES(?,?,?,?)',(f'customer{cid:02}',hash_password('Customer@123'),'customer',cid))



# ======================================================================
# THREE-LANGUAGE TRANSLATIONS
# ======================================================================
"""Simple dictionary based translations for the classroom demo."""
TRIPLES = '''
ภาพรวม|Dashboard|ダッシュボード
สินค้า|Products|商品
ประเภทสินค้า|Categories|カテゴリー
ลูกค้า|Customers|顧客
ลูกค้า|Customer|顧客
คำสั่งซื้อ|Orders|注文
เมนูขนม|Bakery menu|ベーカリーメニュー
ตะกร้า|Cart|カート
คำสั่งซื้อของฉัน|My orders|注文履歴
ร้านเบเกอรี่ • ระบบจัดการ|Bakery management|ベーカリー管理
พื้นที่ทำงาน|Workspace|ワークスペース
ชื่อสินค้า|Product name|商品名
ประเภท|Category|カテゴリー
ราคา (บาท)|Price (THB)|価格（バーツ）
ราคา|Price|価格
จำนวนคงเหลือ|Stock quantity|在庫数
คงเหลือ|In stock|在庫
รายละเอียด|Description|説明
คำเตือนสำหรับผู้แพ้อาหาร|Allergen warning|アレルゲン情報
รูปสินค้า|Product image|商品画像
อัปโหลดรูปใหม่|Upload new image|新しい画像をアップロード
ชื่อประเภท|Category name|カテゴリー名
จำนวนสินค้า|Product count|Product count
ชื่อลูกค้า|Customer name|顧客名
เบอร์โทรศัพท์|Phone number|電話番号
อีเมล|Email|メール
แก้ไข|Edit|編集
เพิ่ม|Add|追加
ลบ|Delete|削除
ดู|View|表示
ยกเลิก|Cancel|キャンセル
สำเร็จ|Completed|完了
บันทึกข้อมูล|Save changes|保存
บันทึกข้อมูลเรียบร้อย|Changes saved.|保存しました。
ลบข้อมูลเรียบร้อย|Record deleted.|削除しました。
ข้อมูลซ้ำหรือไม่ตรงกับเงื่อนไขฐานข้อมูล|Duplicate or invalid record.|重複または無効なデータです。
ไม่สามารถลบได้ เนื่องจากมีข้อมูลในตารางอื่นอ้างอิงอยู่|Cannot delete: linked records exist.|関連データがあるため削除できません。
บันทึกคำสั่งซื้อเรียบร้อย|Order saved.|注文を保存しました。
ลบคำสั่งซื้อและปรับสต็อกเรียบร้อย|Order deleted and stock updated.|注文を削除し在庫を更新しました。
แบบฟอร์มหมดอายุ กรุณาเปิดหน้าใหม่|Form expired. Reload the page.|フォームの有効期限切れです。再読み込みしてください。
อีเมลไม่ถูกต้อง|Invalid email address.|メールアドレスが無効です。
กรอกข้อมูลให้ครบถ้วนก่อนบันทึก|Complete the required fields before saving.|必須項目を入力してください。
เลือกประเภทสินค้า|Select a category|カテゴリーを選択
สวัสดี, Sweet Bakery|Welcome to Sweet Bakery|Sweet Bakeryへようこそ
จัดการสินค้า ลูกค้า และยอดขายของร้านได้ในที่เดียว|Manage products, customers and sales in one place.|商品、顧客、売上を一元管理できます。
บันทึกคำสั่งซื้อ|Save order|注文を保存
เพิ่มคำสั่งซื้อ|New order|新規注文
ยอดขายทั้งหมด|Total sales|総売上
เฉพาะคำสั่งซื้อสำเร็จ|Completed orders only|完了した注文のみ
รายการสินค้า|Products|商品一覧
สินค้าในฐานข้อมูล|Products in database|登録商品
จำนวนลูกค้า|Total customers|顧客数
ลูกค้าที่ลงทะเบียน|Registered customers|登録顧客
รวมรายการยกเลิก|Includes cancelled orders|キャンセルを含む
คำสั่งซื้อล่าสุด|Recent orders|最近の注文
ข้อมูลจาก Orders, Customers และ Order_Details|Orders, customers and order details joined|注文・顧客・注文明細の結合
ดูทั้งหมด|View all|すべて表示
เลขที่|Order no.|注文番号
สถานะ|Status|状態
ยอดรวม|Total|合計
ยังไม่มีคำสั่งซื้อ|No orders yet.|注文はまだありません。
สต็อกใกล้หมด|Low stock|在庫わずか
สินค้าเหลือไม่เกิน 5 ชิ้น|Products with 5 or fewer units|在庫5個以下の商品
ชิ้น|units|個
ไม่มีสินค้าใกล้หมด|All products have sufficient stock.|在庫不足の商品はありません。
จัดการสินค้า|Manage products|商品管理
จัดการ|Manage|管理
เพิ่ม เรียกดู แก้ไข และลบข้อมูลในฐานข้อมูล SQLite|Create, read, update and delete SQLite records.|SQLiteデータを追加・表示・編集・削除します。
รายการ|records|件
ค้นหาข้อมูล|Search records|検索
ค้นหา|Search|検索
ล้าง|Clear|クリア
ยืนยันการลบข้อมูลนี้?|Delete this record?|このデータを削除しますか？
ไม่พบข้อมูล|No records found.|データがありません。
กลับรายการ|Back to list|一覧に戻る
กลับคำสั่งซื้อ|Back to orders|注文一覧に戻る
เลือกสินค้าและจำนวน ระบบจะปรับสต็อกให้โดยอัตโนมัติเมื่อขายสำเร็จ|Select products and quantities. Stock updates automatically on completed sales.|商品と数量を選択してください。販売完了時に在庫が更新されます。
ข้อมูลคำสั่งซื้อ|Order information|注文情報
เลือกลูกค้า|Select a customer|顧客を選択
วันที่|Date|日付
เลือกสินค้า|Choose products|商品を選択
กรอกจำนวนเฉพาะสินค้าที่ต้องการซื้อ (0 = ไม่เลือก)|Enter quantities for the products you want (0 = skip).|購入する商品の数量を入力してください（0は選択しない）。
สต็อกปัจจุบัน|Current stock|現在の在庫
จำนวนสั่งซื้อ|Quantity to order|注文数量
จำนวน|Quantity|数量
ยอดรวมโดยประมาณ|Estimated total|見積合計
รายละเอียดคำสั่งซื้อ|Order details|注文明細
แก้ไขคำสั่งซื้อ|Edit order|注文を編集
รายละเอียดสินค้า|Product details|商品詳細
ราคาขณะขายจาก Order_Details เชื่อมกับ Products|Historical sale prices from joined order details and products.|注文明細と商品を結合した販売時の価格。
ราคาต่อหน่วย|Unit price|単価
รวม|Subtotal|小計
ยอดรวมคำสั่งซื้อ|Order total|注文合計
รายการยกเลิกจะไม่รวมในยอดขายและไม่ตัดสต็อก|Cancelled orders do not count toward sales or reduce stock.|キャンセル注文は売上や在庫に反映されません。
จัดการประวัติการขายและรายละเอียดสินค้าในแต่ละคำสั่งซื้อ|Manage sales history and order line items.|販売履歴と注文明細を管理します。
ประวัติการขาย|Sales history|販売履歴
จำนวนชิ้น|Items|個数
ลบคำสั่งซื้อและคืนสต็อก (ถ้าขายสำเร็จ)?|Delete order and restore stock if completed?|注文を削除し、完了済みの場合は在庫を戻しますか？
ไม่สามารถเปิดหน้านี้ได้|Unable to open this page|ページを開けません
กลับหน้าแรก|Back to home|ホームへ戻る
เข้าสู่ระบบ|Sign in|ログイン
ออกจากระบบ|Sign out|ログアウト
เจ้าของร้าน|Owner|オーナー
ลูกค้าร้าน|Customer|お客様
ชื่อผู้ใช้|Username|ユーザー名
รหัสผ่าน|Password|パスワード
เลือกประเภทผู้ใช้งาน|Choose your account type|アカウントの種類を選択
ยินดีต้อนรับกลับมา|Welcome back|おかえりなさい
ขนมอบสดใหม่ทุกวัน|Freshly baked, every day.|毎日焼きたて。
เข้าสู่ระบบเพื่อเริ่มใช้งาน|Sign in to continue to your bakery.|ログインしてご利用ください。
บัญชีตัวอย่าง|Demo accounts|デモアカウント
ชื่อผู้ใช้ รหัสผ่าน หรือประเภทบัญชีไม่ถูกต้อง|Incorrect username, password or account type.|ユーザー名、パスワード、またはアカウント種別が正しくありません。
ไม่มีสิทธิ์เข้าถึงหน้านี้|You do not have access to this page.|このページへのアクセス権限がありません。
เลือกซื้อสินค้า|Shop bakery|商品を購入
เลือกขนมตามหมวดหมู่ แล้วกดใส่ตะกร้าได้เลย|Browse categories and add bakery items to your cart.|カテゴリーから商品を選び、カートに追加できます。
ใส่ตะกร้า|Add to cart|カートに追加
เพิ่มลงตะกร้าแล้ว|Added to cart.|カートに追加しました。
ไม่มีการชำระเงินจริง ระบบนี้เป็นตัวอย่างสำหรับการเรียน|No real payment is collected. This is a classroom demo.|実際の決済は行いません。学習用デモです。
สินค้าหมด|Sold out|売り切れ
อบสดใหม่|Freshly baked|焼きたて
กรอกราคา 0–1,000,000 บาท และไม่เกิน 2 ตำแหน่ง|Enter a price from 0 to 1,000,000 THB with at most 2 decimals.|0〜1,000,000バーツ、小数点以下2桁まで入力してください。
วันที่ไม่ถูกต้อง|Invalid date.|日付が無効です。
กรุณาเลือกสถานะและสินค้าอย่างน้อย 1 รายการ|Choose a status and at least one product.|状態と商品を1つ以上選択してください。
จำนวนสินค้าต้องเป็นจำนวนเต็มบวก|Quantity must be a positive integer.|数量は正の整数で入力してください。
ไม่พบลูกค้า|Customer not found.|顧客が見つかりません。
ไม่พบคำสั่งซื้อ|Order not found.|注文が見つかりません。
ไม่พบสินค้า|Product not found.|商品が見つかりません。
กรุณาตรวจสอบข้อมูลที่กรอก|Please check the entered values.|入力内容を確認してください。
หน้าตะกร้า|Your cart|カート
สรุปรายการสินค้าในตะกร้า พร้อมตรวจสอบคำเตือนสำหรับผู้แพ้อาหาร|Review your cart items and allergen warnings before ordering.|注文前にカート内の商品とアレルゲン情報を確認してください。
ยังไม่มีสินค้าในตะกร้า|Your cart is empty.|カートは空です。
กลับไปเลือกสินค้า|Back to menu|メニューに戻る。
อัปเดตตะกร้า|Update cart|カートを更新
เพิ่มจำนวน|Increase quantity|数量を増やす
ลดจำนวน|Decrease quantity|数量を減らす
นำออก|Remove|削除
คำเตือน|Warning|注意
สั่งซื้อจากตะกร้า|Checkout cart|カートから注文
จำนวนรวมในตะกร้า|Items in cart|カート内商品数
เลือกซื้อโดยแยกตามหมวดหมู่|Browse by category|カテゴリー別に閲覧
หมวดหมู่ทั้งหมด|All categories|すべてのカテゴリー
รูปภาพตัวอย่างถูกสร้างตามชื่อสินค้าและแก้ไขได้ในหน้าจัดการสินค้า|Sample product images are generated from the product name and can be changed in product management.|サンプル画像は商品名から作成され、商品管理で変更できます。
THE DAILY OVERVIEW|The daily overview|日々の概要
FRESH FROM THE OVEN|Fresh from the oven|焼きたて
DATABASE|Database|データベース
SALES / ORDER EDITOR|Sales / order editor|販売 / 注文編集
SALES / ORDER DETAIL|Sales / order detail|販売 / 注文詳細
SALES / ORDERS|Sales / orders|販売 / 注文
เมนูหลัก|Main menu|メインメニュー
จัดการรูปสินค้า|Manage product image|商品画像管理
ลิงก์หรือพาธรูปภาพ|Image link or path|画像リンクまたはパス
เลือกรูปจากเครื่อง|Choose file from device|デバイスからファイルを選択
ไม่มีรูป|No image|画像なし
เปลี่ยนรูปสินค้าได้โดยอัปโหลดไฟล์ PNG JPG WEBP หรือ SVG|You can replace the product image with a PNG, JPG, WEBP or SVG file.|PNG、JPG、WEBP、SVG 画像に変更できます。
ตะกร้าของฉัน|My cart|マイカート
ดำเนินการสั่งซื้อ|Place order|注文する
กรุณาเพิ่มสินค้าอย่างน้อย 1 ชิ้นในตะกร้า|Please add at least one item to your cart.|カートに1点以上追加してください。
ไม่สามารถเพิ่มสินค้าเกินสต็อกที่มีอยู่|Cannot add more than the available stock.|在庫数を超えて追加できません。
รูปภาพไม่รองรับ|Unsupported image format.|未対応の画像形式です。
ภาพรวมร้าน|Store overview|店舗概要
ลูกค้าสามารถเลือกสินค้าจากเมนูและสั่งซื้อผ่านตะกร้าได้|Customers can browse the menu and order through the cart.|顧客はメニューを見てカート経由で注文できます。
ขนมปัง|Bread|パン
ครัวซองต์|Croissants|クロワッサン
เค้ก|Cakes|ケーキ
คุกกี้|Cookies|クッキー
มัฟฟิน|Muffins|マフィン
พาย|Pies|パイ
ทาร์ต|Tarts|タルト
บราวนี่|Brownies|ブラウニー
โดนัท|Donuts|ドーナツ
สโคน|Scones|スコーン
ขนมปังนมสด|Milk bread|ミルクパン
ขนมปังกระเทียม|Garlic bread|ガーリックパン
ครัวซองต์เนยสด|Butter croissant|バタークロワッサン
ครัวซองต์อัลมอนด์|Almond croissant|アーモンドクロワッサン
เค้กช็อกโกแลต|Chocolate cake|チョコレートケーキ
เค้กสตรอว์เบอร์รี|Strawberry cake|いちごケーキ
คุกกี้ช็อกโกแลตชิป|Chocolate chip cookie|チョコチップクッキー
คุกกี้เนยสด|Butter cookie|バタークッキー
มัฟฟินบลูเบอร์รี|Blueberry muffin|ブルーベリーマフィン
พายแอปเปิล|Apple pie|アップルパイ
ทาร์ตไข่|Egg tart|エッグタルト
บราวนี่ดาร์กช็อกโกแลต|Dark chocolate brownie|ダークチョコブラウニー
โดนัทน้ำตาล|Sugar donut|シュガードーナツ
สโคนแครนเบอร์รี|Cranberry scone|クランベリースコーン
เค้กเลมอน|Lemon cake|レモンケーキ
ลูกค้าตัวอย่าง|Demo customer|デモ顧客
ขนมปังนุ่มหอมเนย เหมาะสำหรับมื้อเช้า|Soft buttery bread, perfect for breakfast.|朝食にぴったりのやわらかいバターパン。
ขนมปังกรอบนอกนุ่มใน รสกระเทียมหอม|Crunchy outside, soft inside with garlic aroma.|外はカリッと中はふんわり、ガーリックの香り。
ครัวซองต์ชั้นบางกรอบ หอมเนยฝรั่งเศส|Flaky croissant with a rich buttery aroma.|層が美しいバター香るクロワッサン。
ครัวซองต์สอดไส้อัลมอนด์ หอมหวานกำลังดี|Sweet almond-filled croissant.|ほどよい甘さのアーモンドクロワッサン。
เค้กช็อกโกแลตเนื้อชุ่มฉ่ำ รสเข้มข้น|Rich and moist chocolate cake.|しっとり濃厚なチョコレートケーキ。
เค้กครีมสดสตรอว์เบอร์รี รสหวานละมุน|Fresh cream cake with strawberries.|いちごと生クリームのやさしい甘さのケーキ。
คุกกี้กรอบนอกนุ่มใน ช็อกโกแลตชิปแน่น ๆ|Crisp cookie packed with chocolate chips.|チョコチップたっぷりのクッキー。
คุกกี้เนยสดหอมละมุน เนื้อกรอบกำลังดี|Buttery cookie with a delicate crunch.|バター香るサクサククッキー。
มัฟฟินเนื้อนุ่มพร้อมบลูเบอร์รีฉ่ำ ๆ|Soft muffin with juicy blueberries.|ジューシーなブルーベリー入りマフィン。
พายแอปเปิลหอมอบเชย ไส้แน่นทุกคำ|Apple pie with cinnamon and rich filling.|シナモン香るアップルパイ。
ทาร์ตไข่คัสตาร์ดเนียนนุ่ม หวานหอม|Smooth custard egg tart.|なめらかなカスタードのエッグタルト。
บราวนี่เนื้อหนึบ เข้มข้นดาร์กช็อกโกแลต|Chewy dark chocolate brownie.|濃厚でねっとりしたブラウニー。
โดนัทเนื้อนุ่มเคลือบน้ำตาลเบา ๆ|Soft donut with a light sugar coating.|やわらかなシュガードーナツ。
สโคนเนื้อร่วนหอมเนย แทรกแครนเบอร์รี|Crumbly scone with cranberry bits.|クランベリー入りの香ばしいスコーン。
เค้กเลมอนหอมสดชื่น เปรี้ยวหวานพอดี|Refreshing lemon cake with a balanced sweet-tart taste.|爽やかなレモンケーキ。
Contains wheat, milk, eggs|Contains wheat, milk, eggs.|小麦・乳・卵を含みます。
Contains wheat, milk|Contains wheat, milk.|小麦・乳を含みます。
Contains wheat, milk, eggs, nuts|Contains wheat, milk, eggs, nuts.|小麦・乳・卵・ナッツを含みます。
'''

MAP = {}
for line in TRIPLES.strip().splitlines():
    th,en,ja = line.split('|')
    MAP[th] = {'th':th, 'en':en, 'ja':ja}

for i in range(1, 11):
    MAP[f'ลูกค้าตัวอย่าง {i:02}'] = {'th':f'ลูกค้าตัวอย่าง {i:02}', 'en':f'Demo customer {i:02}', 'ja':f'デモ顧客 {i:02}'}

for th in ('ขนมปัง','ครัวซองต์','เค้ก','คุกกี้','มัฟฟิน','พาย','ทาร์ต','บราวนี่','โดนัท','สโคน'):
    row = MAP[th]
    MAP[row['en']] = row


def translate(value, lang='en'):
    if value is None:
        return ''
    return MAP.get(str(value), {}).get(lang, value)

# Pre-order terminology; preserve original three-language UI.
for th,en,ja in [
('คำสั่งซื้อ','Pre-orders','予約注文'),('คำสั่งซื้อของฉัน','My pre-orders','予約履歴'),
('เมนูขนม','Pre-order menu','予約メニュー'),('เมนูหลัก','Bakery pre-order menu','ベーカリー予約メニュー'),
('สั่งซื้อจากตะกร้า','Confirm pre-order','予約を確定'),('คำสั่งซื้อของคุณถูกบันทึกแล้ว','Your pre-order has been placed.','予約を受け付けました。'),
('วันรับขนม','Pickup date','受取日'),('กรุณาเลือกวันรับตั้งแต่วันพรุ่งนี้','Choose a pickup date from tomorrow onward.','明日以降の受取日を選択してください。'),
('วันรับสินค้าไม่ถูกต้อง','Invalid pickup date.','受取日が無効です。'),('รอยืนยัน','Pending','確認待ち'),('กำลังเตรียม','Preparing','準備中'),('พร้อมรับ','Ready for pickup','受取可能'),('สำเร็จ','Collected','受取済み'),('ยกเลิก','Cancelled','キャンセル'),
('แผนการผลิต','Production plan','製造計画'),('อัปเดตสถานะ','Update status','状態を更新'),('ทั้งหมด','All','すべて'),
('การจองที่ยังไม่เสร็จ','Active pre-orders','未完了の予約'),('รวมรอเตรียมและพร้อมรับ','Pending, preparing and ready','確認待ち・準備中・受取可能'),
('สินค้าขายดี','Best sellers','人気商品'),('รายการนัดรับพรุ่งนี้','Pre-orders due tomorrow','明日受取の予約'),('ดูแผนการผลิต','View production plan','製造計画を見る'),
('สรุปจำนวนขนมตามวันรับและสินค้า เพื่อวางแผนการอบ','Plan baking quantities by pickup date and product.','受取日と商品別に製造数を計画します。'),
('ตั้งแต่วันที่','From date','開始日'),('ถึงวันที่','To date','終了日'),('รายการผลิตตามการจอง','Pre-order production requirements','予約に基づく製造必要数'),('ไม่รวมรายการที่รับแล้วหรือยกเลิก','Excludes collected and cancelled orders.','受取済みとキャンセルを除外します。'),('ยังต้องเตรียม','Still to prepare','準備が必要'),('จำนวนรวม','Total units','合計数'),('เลยกำหนด','Overdue','期限超過'),
('จำนวนคงเหลือ','Available units','予約可能数'),('คงเหลือ','Available','予約可能'),('สต็อกใกล้หมด','Low availability','予約可能数わずか'),('สินค้าเหลือไม่เกิน 5 ชิ้น','Products with 5 or fewer available units','予約可能数が5個以下の商品'),
('เพิ่มคำสั่งซื้อ','New pre-order','新規予約'),('บันทึกคำสั่งซื้อ','Save pre-order','予約を保存'),('จัดการสินค้า ลูกค้า และยอดขายของร้านได้ในที่เดียว','Manage pre-orders, pickup schedules, products and sales.','予約・受取日程・商品・売上を管理します。'),
('เลือกสินค้าและจำนวน ระบบจะปรับสต็อกให้โดยอัตโนมัติเมื่อขายสำเร็จ','Select quantities. Active bookings reserve stock immediately.','数量を選ぶと予約時に在庫を確保します。'),
('รายการยกเลิกจะไม่รวมในยอดขายและไม่ตัดสต็อก','Cancelled pre-orders restore reserved units and are excluded from sales.','キャンセル時に予約在庫を戻し、売上から除外します。'),
('เฉพาะคำสั่งซื้อสำเร็จ','Collected orders only','受取済みの注文のみ'),('ยอดขายทั้งหมด','Collected sales','受取済み売上'),
('เลือกขนมตามหมวดหมู่ แล้วกดใส่ตะกร้าได้เลย','Choose your bakes, add to cart and schedule pickup.','商品を選び、カートに追加して受取日を指定してください。'),
('คำเตือนตัวอย่าง โปรดตรวจสอบส่วนผสมจริงกับร้าน','Demo allergen information. Verify actual ingredients with the bakery.','アレルゲン情報はサンプルです。実際の原材料を店舗に確認してください。'),
('ลบคำสั่งซื้อและคืนสต็อก (ถ้าขายสำเร็จ)?','Delete this pre-order and restore reserved units if applicable?','予約を削除し、必要に応じて在庫を戻しますか？'),
]:
    MAP[th]={'th':th,'en':en,'ja':ja}
# Keep the action Cancel separate from cancelled status.
MAP['ยกเลิก']={'th':'ยกเลิก','en':'Cancel','ja':'キャンセル'}
MAP['ยกเลิกแล้ว']={'th':'ยกเลิกแล้ว','en':'Cancelled','ja':'キャンセル済み'}
for key,th in [('Contains wheat, milk, eggs','มีข้าวสาลี นม และไข่'),('Contains wheat, milk','มีข้าวสาลีและนม'),('Contains wheat, milk, eggs, nuts','มีข้าวสาลี นม ไข่ และถั่วเปลือกแข็ง')]:
    MAP[key]['th']=th

MAP['รับสินค้าแล้ว']={'th':'รับสินค้าแล้ว','en':'Collected','ja':'受取済み'}
MAP['สำเร็จ']={'th':'สำเร็จ','en':'Completed','ja':'完了'}
MAP['วันที่']={'th':'วันที่จอง','en':'Booking date','ja':'予約日'}

for th,en,ja in [
('เลือกขนมที่ต้องการ แล้วเพิ่มลงตะกร้าได้เลย','Choose the bakery item you want, then add it to your cart.','欲しい商品を選んでカートに追加してください。'),
('ดูรายละเอียด','View details','詳細を見る'),
('กลับไปที่เมนู','Back to menu','メニューに戻る'),
('เมนูใกล้เคียง','Related items','関連商品'),
('ชิ้น','units','個'),
]:
    MAP[th]={'th':th,'en':en,'ja':ja}
MAP['เลือกสินค้าแล้วกดใส่ตะกร้าได้เลย']={'th':'เลือกสินค้าแล้วกดใส่ตะกร้าได้เลย','en':'Choose your bakery items and add them to your cart.','ja':'商品を選び、カートに追加してください。'}



# ======================================================================
# DEMO DATABASE SCHEMA AND SEED DATA
# ======================================================================
DATABASE_SCHEMA = "PRAGMA foreign_keys = ON;\nCREATE TABLE categories (\n category_id INTEGER PRIMARY KEY,\n category_name TEXT NOT NULL UNIQUE CHECK(length(trim(category_name)) > 0),\n description TEXT\n);\nCREATE TABLE products (\n product_id INTEGER PRIMARY KEY,\n product_name TEXT NOT NULL UNIQUE CHECK(length(trim(product_name)) > 0),\n category_id INTEGER NOT NULL REFERENCES categories(category_id) ON DELETE RESTRICT,\n price INTEGER NOT NULL CHECK(typeof(price)='integer' AND price >= 0), -- satang\n stock INTEGER NOT NULL CHECK(typeof(stock)='integer' AND stock >= 0),\n description TEXT,\n allergens TEXT,\n image_path TEXT\n);\nCREATE TABLE customers (\n customer_id INTEGER PRIMARY KEY,\n customer_name TEXT NOT NULL CHECK(length(trim(customer_name)) > 0),\n phone TEXT NOT NULL CHECK(length(trim(phone)) > 0),\n email TEXT UNIQUE\n);\nCREATE TABLE orders (\n order_id INTEGER PRIMARY KEY,\n customer_id INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,\n order_date TEXT NOT NULL CHECK(date(order_date) IS NOT NULL AND date(order_date)=order_date),\n pickup_date TEXT NOT NULL CHECK(date(pickup_date) IS NOT NULL AND date(pickup_date)=pickup_date AND pickup_date>=order_date),\n status TEXT NOT NULL CHECK(status IN ('pending','preparing','ready','completed','cancelled'))\n);\nCREATE TABLE order_details (\n detail_id INTEGER PRIMARY KEY,\n order_id INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,\n product_id INTEGER NOT NULL REFERENCES products(product_id) ON DELETE RESTRICT,\n quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity > 0),\n unit_price INTEGER NOT NULL CHECK(typeof(unit_price)='integer' AND unit_price >= 0), -- satang at sale\n UNIQUE(order_id, product_id)\n);\nCREATE INDEX idx_products_category ON products(category_id);\nCREATE INDEX idx_orders_pickup ON orders(pickup_date,status);\nCREATE INDEX idx_orders_customer ON orders(customer_id);\nCREATE INDEX idx_details_product ON order_details(product_id);\n"
"""Create a fresh demo database. Existing data is protected unless --reset is used."""
import argparse
from pathlib import Path
from datetime import date, timedelta

ROOT=Path(__file__).resolve().parent

PRODUCTS=[
    ('ขนมปังนมสด',1,45,40,'ขนมปังนุ่มหอมเนย เหมาะสำหรับมื้อเช้า','Contains wheat, milk, eggs','product_images_real/milk_bread.jpg'),
    ('ขนมปังกระเทียม',1,39,30,'ขนมปังกรอบนอกนุ่มใน รสกระเทียมหอม','Contains wheat, milk','product_images_real/garlic_bread.jpg'),
    ('ครัวซองต์เนยสด',2,65,40,'ครัวซองต์ชั้นบางกรอบ หอมเนยฝรั่งเศส','Contains wheat, milk, eggs','product_images_real/butter_croissant.jpg'),
    ('ครัวซองต์อัลมอนด์',2,85,25,'ครัวซองต์สอดไส้อัลมอนด์ หอมหวานกำลังดี','Contains wheat, milk, eggs, nuts','product_images_real/almond_croissant.jpg'),
    ('เค้กช็อกโกแลต',3,89,25,'เค้กช็อกโกแลตเนื้อชุ่มฉ่ำ รสเข้มข้น','Contains wheat, milk, eggs','product_images_real/chocolate_cake.jpg'),
    ('เค้กสตรอว์เบอร์รี',3,95,22,'เค้กครีมสดสตรอว์เบอร์รี รสหวานละมุน','Contains wheat, milk, eggs','product_images_real/strawberry_cake.jpg'),
    ('คุกกี้ช็อกโกแลตชิป',4,25,45,'คุกกี้กรอบนอกนุ่มใน ช็อกโกแลตชิปแน่น ๆ','Contains wheat, milk, eggs','product_images_real/choc_chip_cookie.jpg'),
    ('คุกกี้เนยสด',4,29,30,'คุกกี้เนยสดหอมละมุน เนื้อกรอบกำลังดี','Contains wheat, milk, eggs','product_images_real/butter_cookie.jpg'),
    ('มัฟฟินบลูเบอร์รี',5,55,20,'มัฟฟินเนื้อนุ่มพร้อมบลูเบอร์รีฉ่ำ ๆ','Contains wheat, milk, eggs','product_images_real/blueberry_muffin.jpg'),
    ('พายแอปเปิล',6,69,18,'พายแอปเปิลหอมอบเชย ไส้แน่นทุกคำ','Contains wheat, milk','product_images_real/apple_pie.jpg'),
    ('ทาร์ตไข่',7,35,25,'ทาร์ตไข่คัสตาร์ดเนียนนุ่ม หวานหอม','Contains wheat, milk, eggs','product_images_real/egg_tart.jpg'),
    ('บราวนี่ดาร์กช็อกโกแลต',8,59,20,'บราวนี่เนื้อหนึบ เข้มข้นดาร์กช็อกโกแลต','Contains wheat, milk, eggs','product_images_real/dark_brownie.jpg'),
    ('โดนัทน้ำตาล',9,30,22,'โดนัทเนื้อนุ่มเคลือบน้ำตาลเบา ๆ','Contains wheat, milk, eggs','product_images_real/sugar_donut.jpg'),
    ('สโคนแครนเบอร์รี',10,60,15,'สโคนเนื้อร่วนหอมเนย แทรกแครนเบอร์รี','Contains wheat, milk, eggs','product_images_real/cranberry_scone.jpg'),
    ('เค้กเลมอน',3,79,4,'เค้กเลมอนหอมสดชื่น เปรี้ยวหวานพอดี','Contains wheat, milk, eggs','product_images_real/lemon_cake.jpg'),
]


def seed(path=DB_PATH, reset=False):
    path=Path(path)
    if path.exists():
        if not reset:
            raise FileExistsError(f'{path} already exists; use --reset only to erase demo data')
        path.unlink()
    db=connect(path)
    try:
        db.executescript(DATABASE_SCHEMA)
        categories=[('ขนมปัง','Bread'),('ครัวซองต์','Croissants'),('เค้ก','Cake'),('คุกกี้','Cookies'),('มัฟฟิน','Muffins'),('พาย','Pies'),('ทาร์ต','Tarts'),('บราวนี่','Brownies'),('โดนัท','Donuts'),('สโคน','Scones')]
        with db:
            db.executemany('INSERT INTO categories(category_name,description) VALUES(?,?)',categories)
            db.executemany(
                'INSERT INTO products(product_name,category_id,price,stock,description,allergens,image_path) VALUES(?,?,?,?,?,?,?)',
                [(n,c,p*100,s,d,a,img) for n,c,p,s,d,a,img in PRODUCTS]
            )
            db.executemany('INSERT INTO customers(customer_name,phone,email) VALUES(?,?,?)',[(f'ลูกค้าตัวอย่าง {i:02}',f'000000{i:04}',f'demo{i:02}@example.com' if i%2 else None) for i in range(1,11)])
        for i in range(10):
            status=['completed','completed','completed','completed','completed','pending','preparing','ready','cancelled','pending'][i]
            pickup=today()+timedelta(days=i-5 if i<5 else 1+(i-5)//2)
            ordered=min(today()-timedelta(days=2), pickup-timedelta(days=1))
            save_order(db,i+1,ordered.isoformat(),status,{i+1:2,(i+5)%15+1:1},pickup_date=pickup.isoformat())
        ensure_accounts(db)
    finally:
        db.close()




# ======================================================================
# FLASK WEB APPLICATION
# ======================================================================
"""Sweet Bakery – Flask web application for IT234."""
import os
import secrets
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from flask import Flask, g, render_template, request, redirect, url_for, flash, abort, session
from werkzeug.utils import secure_filename

app = Flask(__name__, static_folder='templates/assets', static_url_path='/static')
app.config.update(
    SECRET_KEY=os.environ.get('SECRET_KEY') or secrets.token_hex(32),
    DATABASE=DB_PATH,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
)
app.jinja_env.filters['money'] = money

UPLOAD_DIR = Path(app.static_folder) / 'uploads'
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp', 'gif', 'svg'}


def t(value):
    return translate(value, session.get('lang', 'en'))

app.jinja_env.globals['t'] = t


CONFIG = {
    'products': {
        'label': 'สินค้า',
        'singular': 'สินค้า',
        'id': 'product_id',
        'fields': [
            ('product_name', 'ชื่อสินค้า', 'text', True),
            ('category_id', 'ประเภทสินค้า', 'category', True),
            ('price', 'ราคา (บาท)', 'price', True),
            ('stock', 'จำนวนคงเหลือ', 'number', True),
            ('description', 'รายละเอียด', 'textarea', False),
            ('allergens', 'คำเตือนสำหรับผู้แพ้อาหาร', 'textarea', False),
            ('image_path', 'ลิงก์หรือพาธรูปภาพ', 'text', False),
        ],
        'columns': [
            ('image_path', 'รูปสินค้า'),
            ('product_name', 'ชื่อสินค้า'),
            ('category_name', 'ประเภท'),
            ('price', 'ราคา'),
            ('stock', 'คงเหลือ'),
            ('allergens', 'คำเตือนสำหรับผู้แพ้อาหาร'),
        ],
        'query': 'SELECT p.*, c.category_name FROM products p JOIN categories c ON p.category_id=c.category_id ORDER BY p.category_id, p.product_name',
    },
    'categories': {
        'label': 'ประเภทสินค้า',
        'singular': 'ประเภทสินค้า',
        'id': 'category_id',
        'fields': [
            ('category_name', 'ชื่อประเภท', 'text', True),
            ('description', 'รายละเอียด', 'textarea', False),
        ],
        'columns': [
            ('category_name', 'ชื่อประเภท'),
            ('description', 'รายละเอียด'),
            ('product_count', 'จำนวนสินค้า'),
        ],
        'query': 'SELECT c.*, COUNT(p.product_id) AS product_count FROM categories c LEFT JOIN products p ON c.category_id=p.category_id GROUP BY c.category_id ORDER BY c.category_id',
    },
    'customers': {
        'label': 'ลูกค้า',
        'singular': 'ลูกค้า',
        'id': 'customer_id',
        'fields': [
            ('customer_name', 'ชื่อลูกค้า', 'text', True),
            ('phone', 'เบอร์โทรศัพท์', 'tel', True),
            ('email', 'อีเมล', 'email', False),
        ],
        'columns': [
            ('customer_name', 'ชื่อลูกค้า'),
            ('phone', 'เบอร์โทรศัพท์'),
            ('email', 'อีเมล'),
        ],
        'query': 'SELECT * FROM customers ORDER BY customer_id DESC',
    },
}


def local_error(e):
    msg = str(e)
    if t(msg) != msg or session.get('lang', 'en') == 'th':
        return t(msg)
    if msg.startswith('สต็อก ') and msg.endswith(' ไม่เพียงพอ'):
        item = msg.removeprefix('สต็อก ').removesuffix(' ไม่เพียงพอ').strip()
        prefix = 'Insufficient stock: ' if session.get('lang', 'en') == 'en' else '在庫不足: '
        return prefix + str(t(item))
    return t('กรุณาตรวจสอบข้อมูลที่กรอก')


def db():
    if 'db' not in g:
        g.db = connect(app.config['DATABASE'])
        ensure_accounts(g.db)
    return g.db


@app.teardown_appcontext
def close_db(error):
    connection = g.pop('db', None)
    if connection is not None:
        connection.close()


@app.before_request
def csrf_guard():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_hex(24)
    if request.method == 'POST' and request.endpoint not in ('static', None):
        if not secrets.compare_digest(request.form.get('csrf', ''), session['csrf']):
            abort(400, description='แบบฟอร์มหมดอายุ กรุณาเปิดหน้าใหม่')


@app.before_request
def access_guard():
    g.user = None
    if session.get('account_id'):
        g.user = db().execute('SELECT * FROM accounts WHERE account_id=?', (session['account_id'],)).fetchone()
    if request.endpoint in ('static', 'login', 'language', None):
        return
    if g.user is None:
        return redirect(url_for('login'))
    customer_allowed = {'home', 'shop', 'product_detail', 'cart', 'cart_add', 'cart_update', 'cart_checkout', 'my_orders', 'order_view', 'logout'}
    if g.user['role'] == 'customer' and request.endpoint not in customer_allowed:
        abort(403, description='ไม่มีสิทธิ์เข้าถึงหน้านี้')


@app.context_processor
def shared():
    cart_count = 0
    if session.get('cart'):
        cart_count = sum(int(v) for v in session.get('cart', {}).values())
    return {
        'csrf': session.get('csrf', ''),
        'lang': session.get('lang', 'en'),
        'user': g.get('user'),
        'nav': [('home', 'ภาพรวม', '⌂'), ('products', 'สินค้า', '▦'), ('categories', 'ประเภทสินค้า', '◇'), ('customers', 'ลูกค้า', '◎'), ('orders', 'คำสั่งซื้อ', '▤'), ('production', 'แผนการผลิต', '▥')],
        'statuses': STATUSES,
        'status_label': lambda status: t({'pending':'รอยืนยัน','preparing':'กำลังเตรียม','ready':'พร้อมรับ','completed':'รับสินค้าแล้ว','cancelled':'ยกเลิกแล้ว'}[status]),
        'cart_count': cart_count,
    }


@app.post('/language')
def language():
    lang = request.form.get('lang')
    if lang in ('en', 'th', 'ja'):
        session['lang'] = lang
    target = request.form.get('next', '/')
    if not target.startswith('/') or target.startswith('//') or '\\' in target:
        target = '/'
    return redirect(target)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if g.user:
        return redirect(url_for('home'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        role = request.form.get('role', '')
        account = db().execute('SELECT * FROM accounts WHERE username=?', (username,)).fetchone()
        if account and account['role'] == role and len(password) <= 256 and check_password(password, account['password_hash']):
            lang = session.get('lang', 'en')
            session.clear()
            session['lang'] = lang
            session['account_id'] = account['account_id']
            session['cart'] = {}
            return redirect(url_for('home'))
        flash(t('ชื่อผู้ใช้ รหัสผ่าน หรือประเภทบัญชีไม่ถูกต้อง'), 'error')
    return render_template('login.html', active='')


@app.post('/logout')
def logout():
    lang = session.get('lang', 'en')
    session.clear()
    session['lang'] = lang
    return redirect(url_for('login'))


def get_cart_state():
    cart = session.get('cart', {})
    clean = {}
    for pid, qty in cart.items():
        try:
            q = int(qty)
            if q > 0:
                clean[str(int(pid))] = q
        except (TypeError, ValueError):
            continue
    session['cart'] = clean
    return clean


def set_cart_state(cart):
    session['cart'] = {str(int(pid)): int(qty) for pid, qty in cart.items() if int(qty) > 0}


def product_rows():
    return db().execute('SELECT p.*, c.category_name FROM products p JOIN categories c ON p.category_id=c.category_id ORDER BY c.category_name, p.product_name').fetchall()


def category_rows():
    return db().execute('SELECT * FROM categories ORDER BY category_id').fetchall()


def product_detail_row(pid):
    return db().execute('SELECT p.*, c.category_name FROM products p JOIN categories c ON p.category_id=c.category_id WHERE p.product_id=?', (pid,)).fetchone()


def grouped_products():
    rows = product_rows()
    by_id = {}
    groups = []
    for row in rows:
        cid = row['category_id']
        if cid not in by_id:
            block = {'category_id': cid, 'category_name': row['category_name'], 'items': []}
            by_id[cid] = block
            groups.append(block)
        by_id[cid]['items'].append(row)
    return groups


def cart_lines():
    cart = get_cart_state()
    if not cart:
        return [], 0, 0
    ids = [int(pid) for pid in cart.keys()]
    placeholders = ','.join('?' for _ in ids)
    rows = db().execute(
        f'''SELECT p.*, c.category_name
            FROM products p JOIN categories c ON p.category_id=c.category_id
            WHERE p.product_id IN ({placeholders})''',
        ids,
    ).fetchall()
    row_map = {r['product_id']: r for r in rows}
    items = []
    total = 0
    count = 0
    changed = False
    for pid in ids:
        row = row_map.get(pid)
        if not row:
            cart.pop(str(pid), None)
            changed = True
            continue
        qty = min(cart[str(pid)], row['stock'])
        if qty != cart[str(pid)]:
            cart[str(pid)] = qty
            changed = True
        if qty <= 0:
            cart.pop(str(pid), None)
            changed = True
            continue
        subtotal = qty * row['price']
        total += subtotal
        count += qty
        items.append({'product': row, 'qty': qty, 'subtotal': subtotal})
    if changed:
        set_cart_state(cart)
    return items, total, count


def config_for(table):
    if table not in CONFIG:
        abort(404)
    return CONFIG[table]


def clean_fields(cfg):
    values = []
    for key, label, kind, req in cfg['fields']:
        raw = request.form.get(key, '').strip()
        if kind == 'price':
            val = parse_price(raw)
        elif kind == 'number':
            val = number(raw, label)
        elif kind == 'category':
            val = number(raw, label, 1)
        else:
            val = required(raw, label) if req else raw or None
            if kind == 'email' and val and ('@' not in val or val.startswith('@') or val.endswith('@')):
                raise ValueError('อีเมลไม่ถูกต้อง')
        values.append(val)
    return values


def allowed_image(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


def save_uploaded_image(file_storage):
    filename = secure_filename(file_storage.filename or '')
    if not filename or not allowed_image(filename):
        raise ValueError('รูปภาพไม่รองรับ')
    stem = Path(filename).stem[:60] or 'product'
    ext = Path(filename).suffix.lower()
    new_name = f'{stem}-{secrets.token_hex(4)}{ext}'
    path = UPLOAD_DIR / new_name
    file_storage.save(path)
    return f'uploads/{new_name}'


@app.get('/')
def home():
    if g.user['role'] == 'customer':
        return redirect(url_for('shop'))
    return render_template('index.html', active='home', stats=dashboard(db()))


@app.get('/shop')
def shop():
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    return render_template('shop.html', active='shop', groups=grouped_products(), categories=category_rows())


@app.get('/shop/product/<int:pid>')
def product_detail(pid):
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    product = product_detail_row(pid)
    if not product:
        abort(404)
    related = db().execute('SELECT p.*, c.category_name FROM products p JOIN categories c ON p.category_id=c.category_id WHERE p.category_id=? AND p.product_id<>? ORDER BY p.product_name LIMIT 4', (product['category_id'], pid)).fetchall()
    return render_template('product_detail.html', active='shop', product=product, related=related)


@app.get('/cart')
def cart():
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    items, total, count = cart_lines()
    return render_template('cart.html', active='cart', items=items, total=total, count=count, min_pickup=(today()+timedelta(days=1)).isoformat())


@app.post('/cart/add')
def cart_add():
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    try:
        pid = number(request.form.get('product_id'), 'สินค้า', 1)
        qty = number(request.form.get('quantity', '1') or '1', 'จำนวนสินค้า', 1)
    except ValueError as e:
        flash(local_error(e), 'error')
        return redirect(url_for('shop'))
    product = db().execute('SELECT * FROM products WHERE product_id=?', (pid,)).fetchone()
    if not product:
        flash(t('ไม่พบสินค้า'), 'error')
        return redirect(url_for('shop'))
    cart = get_cart_state()
    new_qty = cart.get(str(pid), 0) + qty
    if new_qty > product['stock']:
        flash(t('ไม่สามารถเพิ่มสินค้าเกินสต็อกที่มีอยู่'), 'error')
    else:
        cart[str(pid)] = new_qty
        set_cart_state(cart)
        flash(t('เพิ่มลงตะกร้าแล้ว'), 'success')
    target = request.form.get('next', '')
    if target != url_for('product_detail', pid=pid):
        target = url_for('shop')
    return redirect(target)


@app.post('/cart/update')
def cart_update():
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    cart = get_cart_state()
    action = request.form.get('action', 'set')
    pid = request.form.get('product_id')
    if action in {'inc', 'dec', 'remove'} and pid:
        try:
            product_id = int(pid)
        except ValueError:
            product_id = None
        if product_id is not None and str(product_id) in cart:
            row = db().execute('SELECT stock FROM products WHERE product_id=?', (product_id,)).fetchone()
            current = cart.get(str(product_id), 0)
            if action == 'inc':
                if row and current < row['stock']:
                    cart[str(product_id)] = current + 1
                else:
                    flash(t('ไม่สามารถเพิ่มสินค้าเกินสต็อกที่มีอยู่'), 'error')
            elif action == 'dec':
                if current > 1:
                    cart[str(product_id)] = current - 1
                else:
                    cart.pop(str(product_id), None)
            else:
                cart.pop(str(product_id), None)
        set_cart_state(cart)
        return redirect(url_for('cart'))

    for key, value in request.form.items():
        if key.startswith('qty_'):
            pid = key.split('_', 1)[1]
            try:
                qty = max(0, int(value or '0'))
            except ValueError:
                qty = 0
            row = db().execute('SELECT stock FROM products WHERE product_id=?', (pid,)).fetchone()
            if row:
                qty = min(qty, row['stock'])
            if qty:
                cart[str(int(pid))] = qty
            else:
                cart.pop(str(int(pid)), None)
    set_cart_state(cart)
    return redirect(url_for('cart'))


@app.post('/cart/checkout')
def cart_checkout():
    if g.user['role'] != 'customer':
        return redirect(url_for('home'))
    items, _, count = cart_lines()
    if not count:
        flash(t('กรุณาเพิ่มสินค้าอย่างน้อย 1 ชิ้นในตะกร้า'), 'error')
        return redirect(url_for('shop'))
    lines = {item['product']['product_id']: item['qty'] for item in items}
    try:
        pickup = request.form.get('pickup_date','')
        if not pickup or date.fromisoformat(pickup).isoformat()!=pickup or pickup <= today().isoformat():
            raise ValueError('กรุณาเลือกวันรับตั้งแต่วันพรุ่งนี้')
        oid = save_order(db(), g.user['customer_id'], today().isoformat(), 'pending', lines, pickup_date=pickup)
        session['cart'] = {}
        flash(t('คำสั่งซื้อของคุณถูกบันทึกแล้ว'), 'success')
        return redirect(url_for('order_view', oid=oid))
    except (ValueError, sqlite3.IntegrityError) as e:
        flash(local_error(e), 'error')
        return redirect(url_for('cart'))


@app.get('/my-orders')
def my_orders():
    if g.user['role'] != 'customer':
        return redirect(url_for('orders'))
    rows = db().execute(ORDER_SUMMARY.replace(' GROUP BY', ' WHERE o.customer_id=? GROUP BY'), (g.user['customer_id'],)).fetchall()
    return render_template('orders.html', active='my_orders', rows=rows)


@app.get('/manage/<table>')
def listing(table):
    cfg = config_for(table)
    rows = db().execute(cfg['query']).fetchall()
    q = request.args.get('q', '').strip()
    if q:
        rows = [r for r in rows if any(q.casefold() in (str(r[k] or '') + ' ' + str(t(r[k]))).casefold() for k, _ in cfg['columns'])]
    return render_template('list.html', active=table, table=table, cfg=cfg, rows=rows, q=q)


@app.route('/manage/<table>/new', methods=['GET', 'POST'])
@app.route('/manage/<table>/<int:rid>/edit', methods=['GET', 'POST'])
def edit_record(table, rid=None):
    cfg = config_for(table)
    record = {}
    if rid is not None:
        row = db().execute(f"SELECT * FROM {table} WHERE {cfg['id']}=?", (rid,)).fetchone()
        if not row:
            abort(404)
        record = dict(row)
        if 'price' in record and record['price'] is not None:
            record['price'] = f"{record['price']/100:.2f}"
    if request.method == 'POST':
        record = request.form.to_dict()
        try:
            values = clean_fields(cfg)
            keys = [f[0] for f in cfg['fields']]
            if table == 'products':
                upload = request.files.get('image_file')
                if upload and upload.filename:
                    image_path = save_uploaded_image(upload)
                    values[keys.index('image_path')] = image_path
            with db():
                if rid is None:
                    db().execute(f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' for _ in keys)})", values)
                else:
                    db().execute(f"UPDATE {table} SET {','.join(k+'=?' for k in keys)} WHERE {cfg['id']}=?", [*values, rid])
            flash(t('บันทึกข้อมูลเรียบร้อย'), 'success')
            return redirect(url_for('listing', table=table))
        except ValueError as e:
            flash(local_error(e), 'error')
        except sqlite3.IntegrityError:
            flash(t('ข้อมูลซ้ำหรือไม่ตรงกับเงื่อนไขฐานข้อมูล'), 'error')
    categories = db().execute('SELECT * FROM categories ORDER BY category_name').fetchall()
    return render_template('form.html', active=table, table=table, cfg=cfg, record=record, rid=rid, categories=categories)


@app.post('/manage/<table>/<int:rid>/delete')
def delete_record(table, rid):
    cfg = config_for(table)
    try:
        with db():
            result = db().execute(f"DELETE FROM {table} WHERE {cfg['id']}=?", (rid,))
            if not result.rowcount:
                abort(404)
        flash(t('ลบข้อมูลเรียบร้อย'), 'success')
    except sqlite3.IntegrityError:
        flash(t('ไม่สามารถลบได้ เนื่องจากมีข้อมูลในตารางอื่นอ้างอิงอยู่'), 'error')
    return redirect(url_for('listing', table=table))


@app.get('/orders')
def orders():
    rows=db().execute(ORDER_SUMMARY).fetchall()
    status=request.args.get('status','')
    if status in STATUSES: rows=[r for r in rows if r['status']==status]
    return render_template('orders.html', active='orders', rows=rows, status=status)


@app.get('/production')
def production():
    start=request.args.get('start',''); end=request.args.get('end','')
    try:
        for value in (start,end):
            if value and date.fromisoformat(value).isoformat()!=value: raise ValueError
        if start and end and start>end: raise ValueError
    except ValueError:
        flash(t('วันรับสินค้าไม่ถูกต้อง'),'error'); return redirect(url_for('production'))
    rows=production_plan(db(),start,end)
    return render_template('production.html',active='production',rows=rows,start=start,end=end,today=today().isoformat())

@app.post('/orders/<int:oid>/status')
def order_status(oid):
    old=db().execute('SELECT * FROM orders WHERE order_id=?',(oid,)).fetchone()
    if not old: abort(404)
    try:
        lines={r['product_id']:r['quantity'] for r in db().execute(DETAILS,(oid,))}
        save_order(db(),old['customer_id'],old['order_date'],request.form.get('status'),lines,oid,pickup_date=old['pickup_date'])
        flash(t('บันทึกคำสั่งซื้อเรียบร้อย'),'success')
    except (ValueError,sqlite3.IntegrityError) as e: flash(local_error(e),'error')
    return redirect(url_for('order_view',oid=oid))

@app.get('/orders/<int:oid>')
def order_view(oid):
    order = db().execute('SELECT o.*, c.customer_name FROM orders o JOIN customers c ON o.customer_id=c.customer_id WHERE o.order_id=?', (oid,)).fetchone()
    if not order:
        abort(404)
    if g.user['role'] == 'customer' and order['customer_id'] != g.user['customer_id']:
        abort(403, description='ไม่มีสิทธิ์เข้าถึงหน้านี้')
    lines = db().execute(DETAILS, (oid,)).fetchall()
    return render_template('order_view.html', active='my_orders' if g.user['role']=='customer' else 'orders', order=order, lines=lines, total=sum(r['quantity'] * r['unit_price'] for r in lines))


@app.route('/orders/new', methods=['GET', 'POST'])
@app.route('/orders/<int:oid>/edit', methods=['GET', 'POST'])
def order_form(oid=None):
    record = {'order_date': today().isoformat(), 'pickup_date': (today()+timedelta(days=1)).isoformat(), 'status': 'pending', 'customer_id': ''}
    quantities = {}
    historic = {}
    if oid is not None:
        old = db().execute('SELECT * FROM orders WHERE order_id=?', (oid,)).fetchone()
        if not old:
            abort(404)
        record = dict(old)
        historic = {r['product_id']: r for r in db().execute(DETAILS, (oid,))}
        quantities = {pid: r['quantity'] for pid, r in historic.items()}
    products = db().execute('SELECT p.*, c.category_name FROM products p JOIN categories c ON p.category_id=c.category_id ORDER BY c.category_name, p.product_name').fetchall()
    if request.method == 'POST':
        record = request.form.to_dict()
        quantities = {}
        try:
            for p in products:
                qty = number(request.form.get(f"qty_{p['product_id']}", '0') or '0', 'จำนวนสินค้า')
                if qty:
                    quantities[p['product_id']] = qty
            new_id = save_order(db(), number(record.get('customer_id'), 'ลูกค้า', 1), record.get('order_date'), record.get('status'), quantities, oid, pickup_date=record.get('pickup_date'))
            flash(t('บันทึกคำสั่งซื้อเรียบร้อย'), 'success')
            return redirect(url_for('order_view', oid=new_id))
        except (ValueError, sqlite3.IntegrityError) as e:
            flash(local_error(e), 'error')
    customers = db().execute('SELECT * FROM customers ORDER BY customer_name').fetchall()
    return render_template('order_form.html', active='orders', oid=oid, record=record, quantities=quantities, historic=historic, products=products, customers=customers)


@app.post('/orders/<int:oid>/delete')
def remove_order(oid):
    try:
        delete_order(db(), oid)
        flash(t('ลบคำสั่งซื้อและปรับสต็อกเรียบร้อย'), 'success')
    except ValueError as e:
        flash(local_error(e), 'error')
    return redirect(url_for('orders'))


@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(400)
def error_page(e):
    return render_template('error.html', active='', error=e), e.code





# ======================================================================
# COMMAND-LINE MAINTENANCE
# ======================================================================

# Optional maintenance commands (not needed for normal website use).
def main():
    import argparse
    import getpass
    parser = argparse.ArgumentParser(description='Smart Bakery Pre-Order System')
    subs = parser.add_subparsers(dest='command')
    seed_parser = subs.add_parser('seed', help='Create demo database; --reset deletes existing data')
    seed_parser.add_argument('--reset', action='store_true')
    account_parser = subs.add_parser('account', help='Change password or create a customer login')
    account_parser.add_argument('username')
    account_parser.add_argument('--customer-id', type=int)
    subs.add_parser('update-images', help='Update legacy demo image paths without deleting data')
    args = parser.parse_args()
    if args.command == 'seed':
        try:
            seed(reset=args.reset)
            print('Created database.db (76 records)')
        except FileExistsError as e:
            parser.error(str(e))
    elif args.command == 'account':
        password = getpass.getpass('New password (at least 10 characters): ')
        if len(password) < 10 or password != getpass.getpass('Confirm password: '):
            parser.error('Password too short or confirmation mismatch.')
        db = connect()
        ensure_accounts(db)
        try:
            with db:
                if args.customer_id is None:
                    if not db.execute('UPDATE accounts SET password_hash=? WHERE username=?', (hash_password(password), args.username)).rowcount:
                        parser.error('Account not found.')
                else:
                    db.execute('INSERT INTO accounts(username,password_hash,role,customer_id) VALUES(?,?,?,?)', (args.username,hash_password(password),'customer',args.customer_id))
            print('Account saved.')
        finally:
            db.close()
    elif args.command == 'update-images':
        with connect() as conn:
            changed = 0
            for name, category, price, stock, desc, allergens, img in PRODUCTS:
                if not (Path(app.static_folder) / img).is_file():
                    raise RuntimeError('Missing image: '+img)
                cur = conn.execute("UPDATE products SET image_path=? WHERE product_name=? AND (image_path LIKE 'https://source.unsplash.com/%' OR image_path LIKE 'product_images_real/%.png' OR image_path LIKE 'product_images/%.svg')", (img,name))
                changed += cur.rowcount
            print(f'Updated {changed} demo product images; all other data preserved.')
    else:
        app.run(debug=False)

if __name__ == '__main__':
    main()

