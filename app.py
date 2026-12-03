from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import base64, hashlib, hmac, json, math, secrets, sqlite3

ROOT=Path(__file__).parent; DB=ROOT/'data'/'materialloop.db'; SECRET=b'change-this-local-secret-before-deployment'
def db():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c
def hp(value,salt=None):
    salt=salt or secrets.token_bytes(16); return base64.b64encode(salt+hashlib.pbkdf2_hmac('sha256',value.encode(),salt,120000)).decode()
def good(value,stored):
    raw=base64.b64decode(stored); return hmac.compare_digest(hp(value,raw[:16]),stored)
def token(uid):
    raw=str(uid).encode(); return base64.urlsafe_b64encode(raw+b'.'+hmac.new(SECRET,raw,hashlib.sha256).digest()).decode()
def user(headers):
    try:
        raw=base64.urlsafe_b64decode(headers.get('Authorization','').replace('Bearer ','').encode()); ident,sig=raw.split(b'.',1)
        if not hmac.compare_digest(sig,hmac.new(SECRET,ident,hashlib.sha256).digest()): return None
        c=db(); x=c.execute('SELECT * FROM users WHERE id=?',(int(ident),)).fetchone(); c.close(); return x
    except Exception:return None
def init():
    DB.parent.mkdir(exist_ok=True); c=db(); c.executescript('''
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,city TEXT,phone TEXT,address TEXT,role TEXT NOT NULL DEFAULT 'BUYER',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,emoji TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS listings(id INTEGER PRIMARY KEY,seller_id INTEGER NOT NULL,category_id INTEGER NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL,quantity REAL NOT NULL,unit TEXT NOT NULL,price REAL NOT NULL,market_price REAL,image TEXT,condition TEXT NOT NULL,city TEXT NOT NULL,latitude REAL,longitude REAL,status TEXT DEFAULT 'ACTIVE',created_at TEXT DEFAULT CURRENT_TIMESTAMP,FOREIGN KEY(seller_id) REFERENCES users(id),FOREIGN KEY(category_id) REFERENCES categories(id));
    CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER,listing_id INTEGER,PRIMARY KEY(user_id,listing_id));
    CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,listing_id INTEGER,buyer_id INTEGER,quantity REAL,method TEXT,message TEXT,status TEXT DEFAULT 'PENDING',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    ''')
    categories=[('Bricks','🧱'),('Wood','🪵'),('Sand','⌁'),('Cement','◒'),('Tiles','▦'),('Pipes','◯'),('Paint','🎨'),('Metal','⚙'),('Electrical','⚡'),('Other','◇')]
    c.executemany('INSERT OR IGNORE INTO categories(name,emoji) VALUES(?,?)',categories)
    c.commit(); c.close()
def view(c,row,lat=None,lng=None):
    distance=None
    if lat is not None and lng is not None and row['latitude'] is not None:
        a=math.sin(math.radians(row['latitude']-lat)/2)**2+math.cos(math.radians(lat))*math.cos(math.radians(row['latitude']))*math.sin(math.radians(row['longitude']-lng)/2)**2
        distance=round(6371*2*math.asin(math.sqrt(a)),1)
    return {'id':row['id'],'title':row['title'],'category':row['category'],'emoji':row['emoji'],'description':row['description'],'quantity':row['quantity'],'unit':row['unit'],'price':row['price'],'marketPrice':row['market_price'],'image':row['image'],'condition':row['condition'],'city':row['city'],'distanceKm':distance,'seller':row['seller'],'createdAt':row['created_at']}
class App(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(ROOT),**kw)
    def sendj(self,data,code=200):
        raw=json.dumps(data).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.send_header('Access-Control-Allow-Origin','*');self.end_headers();self.wfile.write(raw)
    def body(self):
        try:return json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))))
        except:return {}
    def auth_required(self):
        x=user(self.headers)
        if not x:self.sendj({'error':'Please sign in first'},401); return None
        return x
    def do_OPTIONS(self):self.send_response(204);self.send_header('Access-Control-Allow-Origin','*');self.send_header('Access-Control-Allow-Headers','Content-Type, Authorization');self.send_header('Access-Control-Allow-Methods','GET, POST, DELETE, OPTIONS');self.end_headers()
    def do_GET(self):
        p=urlparse(self.path)
        if not p.path.startswith('/api/'):self.path='/index.html' if p.path=='/' else p.path;return super().do_GET()
        if p.path=='/api/health':return self.sendj({'status':'ok'})
        if not self.auth_required():return
        c=db(); q=parse_qs(p.query); lat=float(q['lat'][0]) if q.get('lat') else None; lng=float(q['lng'][0]) if q.get('lng') else None
        if p.path=='/api/me':
            x=user(self.headers);out={'name':x['name'],'email':x['email'],'city':x['city'],'phone':x['phone'],'address':x['address'],'role':x['role']}
        elif p.path=='/api/categories':out=[dict(x) for x in c.execute('SELECT * FROM categories ORDER BY name')]
        elif p.path=='/api/listings':
            term=q.get('q',[''])[0].lower(); cat=q.get('category',[''])[0]; sql="SELECT l.*,c.name category,c.emoji,u.name seller FROM listings l JOIN categories c ON c.id=l.category_id JOIN users u ON u.id=l.seller_id WHERE l.status='ACTIVE'"; args=[]
            if term:sql+=' AND (lower(l.title) LIKE ? OR lower(l.description) LIKE ?)';args += [f'%{term}%',f'%{term}%']
            if cat:sql+=' AND c.name=?';args.append(cat)
            out=[view(c,x,lat,lng) for x in c.execute(sql,args)]
            out.sort(key=lambda x:x['distanceKm'] if x['distanceKm'] is not None else 999999)
        elif p.path.startswith('/api/listings/'):
            row=c.execute('SELECT l.*,c.name category,c.emoji,u.name seller FROM listings l JOIN categories c ON c.id=l.category_id JOIN users u ON u.id=l.seller_id WHERE l.id=?',(p.path.rsplit('/',1)[-1],)).fetchone();out=view(c,row,lat,lng) if row else {'error':'Listing not found'}
        elif p.path=='/api/favorites':out=[view(c,x,lat,lng) for x in c.execute('SELECT l.*,ca.name category,ca.emoji,u.name seller FROM favorites f JOIN listings l ON l.id=f.listing_id JOIN categories ca ON ca.id=l.category_id JOIN users u ON u.id=l.seller_id WHERE f.user_id=?',(user(self.headers)['id'],))]
        else:c.close();return self.sendj({'error':'Not found'},404)
        c.close();self.sendj(out)
    def do_POST(self):
        p=urlparse(self.path).path; d=self.body(); c=db()
        if p=='/api/auth/register':
            if not all(d.get(k) for k in ('name','email','password')):return self.sendj({'error':'Name, email and password are required'},400)
            role=d.get('role','BUYER');
            if role in ('SUPPLIER','BOTH') and not all(d.get(k) for k in ('phone','address')):return self.sendj({'error':'Suppliers must add a phone number and pickup address'},400)
            try:cur=c.execute('INSERT INTO users(name,email,password,city,phone,address,role) VALUES(?,?,?,?,?,?,?)',(d['name'],d['email'].lower(),hp(d['password']),d.get('city',''),d.get('phone',''),d.get('address',''),role));c.commit();out={'token':token(cur.lastrowid),'user':{'name':d['name'],'email':d['email'],'role':role}}
            except sqlite3.IntegrityError:return self.sendj({'error':'That email is already registered'},409)
        elif p=='/api/auth/login':
            x=c.execute('SELECT * FROM users WHERE email=?',(d.get('email','').lower(),)).fetchone()
            if not x or not good(d.get('password',''),x['password']):return self.sendj({'error':'Incorrect email or password'},401)
            out={'token':token(x['id']),'user':{'name':x['name'],'email':x['email'],'role':x['role']}}
        else:
            x=self.auth_required()
            if not x:return
            if p=='/api/listings':
                if x['role'] not in ('SUPPLIER','BOTH'):return self.sendj({'error':'Only supplier accounts can publish materials'},403)
                cat=c.execute('SELECT id FROM categories WHERE name=?',(d.get('category'),)).fetchone()
                req=('title','description','quantity','unit','price','condition','city')
                if not cat or not all(str(d.get(k,'')) for k in req):return self.sendj({'error':'Complete every listing field'},400)
                cur=c.execute('INSERT INTO listings(seller_id,title,category_id,description,quantity,unit,price,market_price,image,condition,city,latitude,longitude) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(x['id'],d['title'],cat[0],d['description'],float(d['quantity']),d['unit'],float(d['price']),float(d.get('marketPrice') or 0),d.get('image',''),d['condition'],d['city'],d.get('latitude'),d.get('longitude')));c.commit();out={'id':cur.lastrowid}
            elif p.startswith('/api/favorites/'):c.execute('INSERT OR IGNORE INTO favorites VALUES(?,?)',(x['id'],int(p.rsplit('/',1)[-1])));c.commit();out={'ok':True}
            elif p=='/api/orders':
                row=c.execute('SELECT * FROM listings WHERE id=?',(d.get('listingId'),)).fetchone()
                if not row or float(d.get('quantity',0))>row['quantity']:return self.sendj({'error':'Requested quantity is unavailable'},400)
                cur=c.execute('INSERT INTO orders(listing_id,buyer_id,quantity,method,message) VALUES(?,?,?,?,?)',(row['id'],x['id'],d['quantity'],d.get('method','Pickup'),d.get('message','')));c.commit();out={'id':cur.lastrowid,'status':'PENDING'}
            else:return self.sendj({'error':'Not found'},404)
        c.close();self.sendj(out,201 if p in ('/api/auth/register','/api/listings','/api/orders') else 200)
    def do_DELETE(self):
        x=self.auth_required()
        if not x:return
        p=urlparse(self.path).path
        if p.startswith('/api/favorites/'):
            c=db();c.execute('DELETE FROM favorites WHERE user_id=? AND listing_id=?',(x['id'],int(p.rsplit('/',1)[-1])));c.commit();c.close();return self.sendj({'ok':True})
        self.sendj({'error':'Not found'},404)
if __name__=='__main__':
    init();print('MaterialLoop running at http://localhost:8000');ThreadingHTTPServer(('127.0.0.1',8000),App).serve_forever()
