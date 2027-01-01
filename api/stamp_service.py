from flask import Flask
from stamp_upload import upload_bp
from stamp_queries import query_bp

app = Flask(__name__)
app.register_blueprint(upload_bp)
app.register_blueprint(query_bp)
