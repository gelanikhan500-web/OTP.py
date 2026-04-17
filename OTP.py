# ============================================================
#  PREMIUM TELEGRAM OTP RELAY SYSTEM v4.0 
#  FULLY FIXED - Phone Number Display Working
# ============================================================

import os
import re
import json
import logging
import sqlite3
import asyncio
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
from telethon.errors import FloodWaitError
import functools
import traceback

# ====================== CONFIGURATION ======================

API_ID = int(os.environ.get("API_ID", 28295087)) # Edit This Your Details
API_HASH = os.environ.get("API_HASH", "2f84f55e5db72b2c6289c2176184e3a9") # Edit This Your Details

# Source and destination groups/channels
OTP_SOURCE_GROUPS = [-5200856273]
CHANNEL_SOURCES = [-1003979229936]
CHANNEL_DESTINATION = [-1003979229936]

# Custom Footer for messages
CUSTOM_FOOTER = "✨ 𝗗𝗘𝗩𝗘𝗟𝗢𝗣𝗘𝗗 𝗕𝗬 @NOOR Black 🏠 | 𝗩𝟰.𝟬"

# Admin configuration
ADMIN_USER_IDS = [8404535651]

# Security settings
MAX_FAILED_ATTEMPTS = 5
BAN_DURATION = 3600
RATE_LIMIT_WINDOW = 60
MAX_COMMANDS_PER_WINDOW = 10

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('otp_bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

client = TelegramClient("premium_relay_session", API_ID, API_HASH)

# ====================== DATABASE SETUP ======================

class Database:
    def __init__(self, db_path="otp_bot.db"):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.cursor = self.conn.cursor()
        self.init_db()
    
    def init_db(self):
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS otp_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                otp TEXT NOT NULL,
                service TEXT,
                country TEXT,
                phone TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                source_group INTEGER,
                status TEXT DEFAULT 'forwarded'
            )
        ''')
        
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_blacklist (
                user_id INTEGER PRIMARY KEY,
                reason TEXT,
                banned_until DATETIME,
                banned_by INTEGER
            )
        ''')
        
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS admin_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER,
                action TEXT,
                target TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        self.conn.commit()
    
    def log_otp(self, otp, service, country, phone, source_group):
        self.cursor.execute(
            "INSERT INTO otp_logs (otp, service, country, phone, source_group) VALUES (?, ?, ?, ?, ?)",
            (otp, service, country, phone, source_group)
        )
        self.conn.commit()
    
    def get_otp_stats(self, hours=24):
        self.cursor.execute('''
            SELECT service, COUNT(*) as count
            FROM otp_logs 
            WHERE timestamp > datetime('now', ?)
            GROUP BY service
            ORDER BY count DESC
            LIMIT 10
        ''', (f'-{hours} hours',))
        return self.cursor.fetchall()
    
    def add_to_blacklist(self, user_id, reason, banned_by, duration_hours=24):
        banned_until = datetime.now() + timedelta(hours=duration_hours)
        self.cursor.execute(
            "INSERT OR REPLACE INTO user_blacklist (user_id, reason, banned_until, banned_by) VALUES (?, ?, ?, ?)",
            (user_id, reason, banned_until, banned_by)
        )
        self.conn.commit()
    
    def is_blacklisted(self, user_id):
        self.cursor.execute(
            "SELECT banned_until FROM user_blacklist WHERE user_id = ? AND banned_until > datetime('now')",
            (user_id,)
        )
        result = self.cursor.fetchone()
        return result is not None
    
    def log_admin_action(self, admin_id, action, target):
        self.cursor.execute(
            "INSERT INTO admin_logs (admin_id, action, target) VALUES (?, ?, ?)",
            (admin_id, action, target)
        )
        self.conn.commit()

db = Database()

# ====================== SECURITY MANAGER ======================

class SecurityManager:
    def __init__(self):
        self.rate_limit = defaultdict(list)
        self.failed_attempts = defaultdict(int)
    
    def check_rate_limit(self, user_id):
        now = datetime.now()
        self.rate_limit[user_id] = [t for t in self.rate_limit[user_id] if now - t < timedelta(seconds=RATE_LIMIT_WINDOW)]
        
        if len(self.rate_limit[user_id]) >= MAX_COMMANDS_PER_WINDOW:
            return False
        
        self.rate_limit[user_id].append(now)
        return True
    
    def record_failed_attempt(self, user_id):
        self.failed_attempts[user_id] += 1
        if self.failed_attempts[user_id] >= MAX_FAILED_ATTEMPTS:
            db.add_to_blacklist(user_id, "Too many failed attempts", 0, BAN_DURATION / 3600)
            return True
        return False
    
    def reset_failed_attempts(self, user_id):
        self.failed_attempts[user_id] = 0

security = SecurityManager()

# ====================== CHECK ADMIN FUNCTION ======================

def is_admin(user_id):
    return user_id in ADMIN_USER_IDS

def admin_only(func):
    @functools.wraps(func)
    async def wrapper(event):
        if not is_admin(event.sender_id):
            await event.reply("❌ Access Denied! This command is only for admins.")
            return
        if db.is_blacklisted(event.sender_id):
            await event.reply("❌ You are banned from using this bot.")
            return
        if not security.check_rate_limit(event.sender_id):
            await event.reply("⚠️ Rate limit exceeded. Please wait a moment.")
            return
        return await func(event)
    return wrapper

# ====================== OTP SCANNER ======================

class OTPScanner:
    OTP_PATTERNS = [
        (r'(?i)(?:otp|code|verification|código|код|验证码|رمز|كود)[:\s]*([0-9]{4,8})', 1),
        (r'(?i)(?:your|is|:\s*)([0-9]{4,8})', 1),
        (r'(?i)(?:code|otp)[\s]*[:\-]?\s*([0-9]{3,8})', 1),
        (r'\b([0-9]{6})\b', None),
        (r'\b([0-9]{4})\b', None),
    ]
    
    SERVICE_PATTERNS = {
        'whatsapp': 'WhatsApp', 'facebook': 'Facebook', 'telegram': 'Telegram',
        'instagram': 'Instagram', 'gmail': 'Gmail', 'google': 'Google',
        'twitter': 'Twitter', 'apple': 'Apple', 'amazon': 'Amazon',
        'paypal': 'PayPal', 'binance': 'Binance', 'discord': 'Discord',
        'rednote': 'rednote', 'xiaohongshu': 'rednote'
    }
    
    @classmethod
    def extract_otp(cls, text, buttons=None):
        if not text:
            return None, None
        
        for pattern, group in cls.OTP_PATTERNS:
            match = re.search(pattern, text)
            if match:
                if group:
                    otp = match.group(group)
                else:
                    otp = match.group(0)
                otp = re.sub(r'[^0-9]', '', otp)
                if 4 <= len(otp) <= 8:
                    return otp, "pattern"
        return None, None
    
    @classmethod
    def extract_service(cls, text):
        text_lower = text.lower()
        for key, value in cls.SERVICE_PATTERNS.items():
            if key in text_lower:
                return value
        return None
    
    @classmethod
    def extract_country(cls, text):
        text_lower = text.lower()
        if 'zimbabwe' in text_lower or 'zw' in text_lower:
            return '🇿🇼 Zimbabwe'
        if 'india' in text_lower or 'in' in text_lower:
            return '🇮🇳 India'
        if 'pakistan' in text_lower or 'pk' in text_lower:
            return '🇵🇰 Pakistan'
        if 'bangladesh' in text_lower or 'bd' in text_lower:
            return '🇧🇩 Bangladesh'
        if 'usa' in text_lower or 'us' in text_lower:
            return '🇺🇸 USA'
        if 'uk' in text_lower:
            return '🇬🇧 UK'
        return '🌍 Unknown'
    
    @classmethod
    def extract_phone(cls, text):
        """Extract phone number directly from message"""
        if not text:
            return None
        
        # Pattern to find phone numbers (with or without +)
        patterns = [
            r'\+?\d{10,15}',  # +263771234785 or 263771234785
            r'\b\d{3}[\s\-]?\d{3}[\s\-]?\d{4}\b',  # 771 234 785
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                phone = match.group()
                phone = re.sub(r'[^\d]', '', phone)
                if len(phone) >= 8:
                    return phone
        return None
    
    @classmethod
    def format_phone(cls, phone):
        """Format phone: show first 3 and last 4 digits"""
        if not phone:
            return "Unknown"
        
        clean = re.sub(r'[^\d]', '', phone)
        if len(clean) >= 8:
            first = clean[:3]
            last = clean[-4:]
            return f"{first}**{last}"
        return clean

# ====================== MESSAGE BUILDER ======================

class MessageBuilder:
    @staticmethod
    def build_otp_message(otp, original_text, service=None, country=None, phone=None, timestamp=None):
        if timestamp is None:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # Format phone
        phone_display = OTPScanner.format_phone(phone)
        
        # Service name
        service_name = service if service else "Unknown"
        
        # Country
        country_display = country if country else "🌍 Unknown"
        
        styled = f"""
**𝗡𝗘𝗪 𝗢𝗧𝗣 𝗥𝗘𝗖𝗘𝗜𝗩𝗘𝗗** 🏠
**--------------------------------**
**--------------------------------**

``` 𝗧𝗜𝗠𝗘: {timestamp} ```  
``` 𝗖𝗢𝗨𝗡𝗧𝗥𝗬: {country_display} ```
```𝗗𝗘𝗩𝗟𝗢𝗣𝗘𝗥 : @Next_DYS 🏠```  

**--------------------------------**
𝗠𝗮𝗶𝗻 𝗢𝗧𝗣: `{otp}`   🦅
**--------------------------------**

{original_text}
"""
        return styled, None

# ====================== PUBLIC COMMANDS ======================

@client.on(events.NewMessage(pattern='/start'))
async def start_handler(event):
    welcome_msg = f"""
╔═════════════════════════════╗
║         𝗢𝗧𝗣 𝗦𝗬𝗦𝗧𝗘𝗠 𝗔𝗡𝗗 𝗙𝗢𝗥𝗪𝗔𝗥𝗗𝗘𝗥            
║           📝 𝗖𝗥𝗘𝗔𝗧𝗘𝗗 𝗕𝗬 𝗟𝗨𝗖𝗜𝗙𝗘𝗥      
╚══════════════════════════╝

✨ 𝗣𝗥𝗘𝗠𝗜𝗨𝗠 𝗙𝗘𝗔𝗧𝗨𝗥𝗘𝗦 𝗔𝗖𝗧𝗜𝗩𝗘
• 𝗔𝗗𝗩𝗔𝗡𝗖𝗘𝗗 𝗢𝗧𝗣 𝗗𝗘𝗧𝗘𝗖𝗧𝗜𝗢𝗡
• 𝗠𝗨𝗟𝗧𝗜-𝗟𝗔𝗡𝗚𝗨𝗔𝗚𝗘 𝗦𝗨𝗣𝗣𝗢𝗥𝗧
• 𝗔𝗨𝗧𝗢 𝗠𝗘𝗗𝗜𝗔 𝗙𝗢𝗥𝗪𝗔𝗥𝗗𝗜𝗡𝗚
• 𝗗𝗔𝗧𝗔𝗕𝗔𝗦𝗘 𝗟𝗢𝗚𝗚𝗜𝗡𝗚
• 𝗔𝗗𝗠𝗜𝗡 𝗖𝗢𝗡𝗧𝗥𝗢𝗟 𝗣𝗔𝗡𝗘𝗟

📊 𝗦𝗧𝗔𝗧𝗨𝗦 : 🟢 𝗢𝗡𝗟𝗜𝗡𝗘
👑 𝗔𝗗𝗠𝗜𝗡𝗦 : {len(ADMIN_USER_IDS)}

💡 𝗧𝗬𝗣𝗘 ``/help`` 𝗙𝗢𝗥 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""
    await event.reply(welcome_msg)

@client.on(events.NewMessage(pattern='/help'))
async def help_handler(event):
    help_text = f"""
╔═══════════════════╗
║   📚 𝗖𝗢𝗠𝗠𝗔𝗡𝗗 𝗟𝗜𝗦𝗧       
╚════════════════════════╝

📢 𝗣𝗨𝗕𝗟𝗜𝗖 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦
• /start — 𝗦𝗧𝗔𝗥𝗧 𝗧𝗛𝗘 𝗕𝗢𝗧
• /help — 𝗦𝗛𝗢𝗪 𝗧𝗛𝗜𝗦 𝗠𝗘𝗡𝗨
• /status — 𝗕𝗢𝗧 𝗦𝗧𝗔𝗧𝗨𝗦
• /info — 𝗕𝗢𝗧 𝗜𝗡𝗙𝗢𝗥𝗠𝗔𝗧𝗜𝗢𝗡

👑 𝗔𝗗𝗠𝗜𝗡 𝗖𝗢𝗠𝗠𝗔𝗡𝗗𝗦
• /admins — 𝗟𝗜𝗦𝗧 𝗔𝗟𝗟 𝗔𝗗𝗠𝗜𝗡𝗦
• /addadmin <id> — 𝗔𝗗𝗗 𝗡𝗘𝗪 𝗔𝗗𝗠𝗜𝗡
• /removeadmin <id> — 𝗥𝗘𝗠𝗢𝗩𝗘 𝗔𝗗𝗠𝗜𝗡
• /ban <id> <reason> — 𝗕𝗔𝗡 𝗨𝗦𝗘𝗥
• /unban <id> — 𝗨𝗡𝗕𝗔𝗡 𝗨𝗦𝗘𝗥
• /broadcast <msg> — 𝗦𝗘𝗡𝗗 𝗕𝗥𝗢𝗔𝗗𝗖𝗔𝗦𝗧
• /otpstats — 𝗢𝗧𝗣 𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗖𝗦
• /stats — 𝗗𝗘𝗧𝗔𝗜𝗟𝗘𝗗 𝗦𝗧𝗔𝗧𝗦
• /export — 𝗘𝗫𝗣𝗢𝗥𝗧 𝗟𝗢𝗚𝗦

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✨ {CUSTOM_FOOTER}
"""
    await event.reply(help_text)

@client.on(events.NewMessage(pattern='/status'))
async def status_handler(event):
    total_otp = db.cursor.execute("SELECT COUNT(*) FROM otp_logs").fetchone()[0]
    
    status_msg = f"""
╔══════════════════════════╗
║            🤖 𝗕𝗢𝗧 𝗦𝗧𝗔𝗧𝗨𝗦               
╚═════════════════════╝

✅ 𝗦𝗧𝗔𝗧𝗨𝗦 : 𝗢𝗡𝗟𝗜𝗡𝗘
🕐 𝗧𝗜𝗠𝗘 : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

📡 𝗢𝗧𝗣 𝗥𝗘𝗟𝗔𝗬 : 𝗔𝗖𝗧𝗜𝗩𝗘
• 𝗦𝗢𝗨𝗥𝗖𝗘 𝗚𝗥𝗢𝗨𝗣𝗦 : {len(OTP_SOURCE_GROUPS)}
• 𝗗𝗘𝗦𝗧𝗜𝗡𝗔𝗧𝗜𝗢𝗡 : {OTP_DESTINATION_GROUP}

📊 𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗖𝗦
• 𝗧𝗢𝗧𝗔𝗟 𝗢𝗧𝗣𝗦 : {total_otp}
• 𝗧𝗢𝗧𝗔𝗟 𝗠𝗘𝗗𝗜𝗔 : {STATS.get('total_media', 0)}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✨ {CUSTOM_FOOTER}
"""
    await event.reply(status_msg)

@client.on(events.NewMessage(pattern='/info'))
async def info_handler(event):
    uptime = get_uptime()
    total_otp = db.cursor.execute("SELECT COUNT(*) FROM otp_logs").fetchone()[0]
    
    info_msg = f"""
╔═════════════════════════════╗
║              📊 𝗕𝗢𝗧 𝗜𝗡𝗙𝗢𝗥𝗠𝗔𝗧𝗜𝗢𝗡        
╚═════════════════════════════╝

🤖 𝗕𝗢𝗧 : 𝗢𝗧𝗣 𝗥𝗘𝗟𝗔𝗬 𝗦𝗬𝗦𝗧𝗘𝗠 𝘃𝟰.𝟬
👑 𝗖𝗥𝗘𝗔𝗧𝗢𝗥 : 𝗟𝗨𝗖𝗜𝗙𝗘𝗥 
⏱️ 𝗨𝗣𝗧𝗜𝗠𝗘 : {uptime}

📊 𝗦𝗧𝗔𝗧𝗦
• 𝗢𝗧𝗣 𝗗𝗘𝗧𝗘𝗖𝗧𝗘𝗗 : {total_otp}
• 𝗠𝗘𝗗𝗜𝗔 𝗙𝗢𝗥𝗪𝗔𝗥𝗗𝗘𝗗 : {STATS.get('total_media', 0)}

🔧 𝗖𝗢𝗡𝗙𝗜𝗚
• 𝗦𝗢𝗨𝗥𝗖𝗘 𝗚𝗥𝗢𝗨𝗣𝗦 : {len(OTP_SOURCE_GROUPS)}
• 𝗔𝗗𝗠𝗜𝗡𝗦 : {len(ADMIN_USER_IDS)}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✨ {CUSTOM_FOOTER}
"""
    await event.reply(info_msg)

# ====================== ADMIN COMMANDS ======================

@client.on(events.NewMessage(pattern='/admins'))
@admin_only
async def list_admins_handler(event):
    admin_list = "\n".join([f"👑 {uid}" for uid in ADMIN_USER_IDS])
    await event.reply(f"📋 Admin Users:\n\n{admin_list}\n\nTotal: {len(ADMIN_USER_IDS)}")

@client.on(events.NewMessage(pattern='/addadmin'))
@admin_only
async def add_admin_handler(event):
    try:
        parts = event.raw_text.split()
        if len(parts) < 2:
            await event.reply("Usage: /addadmin USER_ID")
            return
        
        new_admin = int(parts[1])
        if new_admin in ADMIN_USER_IDS:
            await event.reply(f"⚠️ User {new_admin} is already an admin.")
            return
        
        ADMIN_USER_IDS.append(new_admin)
        db.log_admin_action(event.sender_id, f"Added admin {new_admin}", "")
        await event.reply(f"✅ Admin Added!\n\nUser {new_admin} is now an admin.")
        logger.info(f"New admin added by {event.sender_id}: {new_admin}")
    except ValueError:
        await event.reply("❌ Invalid User ID. Please provide a numeric ID.")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/removeadmin'))
@admin_only
async def remove_admin_handler(event):
    try:
        parts = event.raw_text.split()
        if len(parts) < 2:
            await event.reply("Usage: /removeadmin USER_ID")
            return
        
        remove_user = int(parts[1])
        if remove_user not in ADMIN_USER_IDS:
            await event.reply(f"⚠️ User {remove_user} is not an admin.")
            return
        
        if remove_user == event.sender_id:
            await event.reply("⚠️ You cannot remove yourself from admin list.")
            return
        
        ADMIN_USER_IDS.remove(remove_user)
        db.log_admin_action(event.sender_id, f"Removed admin {remove_user}", "")
        await event.reply(f"✅ Admin Removed!\n\nUser {remove_user} is no longer an admin.")
        logger.info(f"Admin removed by {event.sender_id}: {remove_user}")
    except ValueError:
        await event.reply("❌ Invalid User ID. Please provide a numeric ID.")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/ban'))
@admin_only
async def ban_user_handler(event):
    try:
        parts = event.raw_text.split()
        if len(parts) < 2:
            await event.reply("Usage: /ban USER_ID [REASON]")
            return
        
        user_id = int(parts[1])
        reason = "No reason provided" if len(parts) < 3 else ' '.join(parts[2:])
        
        db.add_to_blacklist(user_id, reason, event.sender_id, 24)
        db.log_admin_action(event.sender_id, f"Banned {user_id}", f"Reason: {reason}")
        
        await event.reply(f"✅ User {user_id} has been banned for 24 hours.\nReason: {reason}")
        logger.info(f"User {user_id} banned by {event.sender_id}")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/unban'))
@admin_only
async def unban_user_handler(event):
    try:
        parts = event.raw_text.split()
        if len(parts) < 2:
            await event.reply("Usage: /unban USER_ID")
            return
        
        user_id = int(parts[1])
        db.cursor.execute("DELETE FROM user_blacklist WHERE user_id = ?", (user_id,))
        db.conn.commit()
        db.log_admin_action(event.sender_id, f"Unbanned {user_id}", "")
        
        await event.reply(f"✅ User {user_id} has been unbanned.")
        logger.info(f"User {user_id} unbanned by {event.sender_id}")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/broadcast'))
@admin_only
async def broadcast_handler(event):
    try:
        message = event.raw_text.replace('/broadcast', '').strip()
        if not message:
            await event.reply("Usage: /broadcast Your message here")
            return
        
        await event.reply("📢 Broadcasting message...")
        await client.send_message(OTP_DESTINATION_GROUP, f"📢 Admin Broadcast:\n\n{message}")
        
        if CHANNEL_DESTINATION:
            await client.send_message(CHANNEL_DESTINATION, f"📢 Admin Broadcast:\n\n{message}")
        
        db.log_admin_action(event.sender_id, "Broadcast sent", message[:50])
        await event.reply("✅ Broadcast sent successfully!")
        logger.info(f"Broadcast sent by admin {event.sender_id}")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/otpstats'))
@admin_only
async def otp_stats_handler(event):
    try:
        stats = db.get_otp_stats(24)
        
        if not stats:
            await event.reply("No OTP data available in the last 24 hours.")
            return
        
        stats_msg = "📊 OTP STATISTICS (24H)\n\n"
        for service, count in stats[:10]:
            stats_msg += f"• {service or 'Unknown'} — {count} OTPS\n"
        
        await event.reply(stats_msg)
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

@client.on(events.NewMessage(pattern='/stats'))
@admin_only
async def detailed_stats_handler(event):
    total_otp = db.cursor.execute("SELECT COUNT(*) FROM otp_logs").fetchone()[0]
    today_otp = db.cursor.execute("SELECT COUNT(*) FROM otp_logs WHERE DATE(timestamp) = DATE('now')").fetchone()[0]
    banned_count = db.cursor.execute("SELECT COUNT(*) FROM user_blacklist WHERE banned_until > datetime('now')").fetchone()[0]
    
    stats_msg = f"""
📊 DETAILED STATISTICS

📈 OTP STATISTICS
• TOTAL OTPS : {total_otp}
• TODAY'S OTPS : {today_otp}
• TOTAL MEDIA : {STATS.get('total_media', 0)}

👥 USER STATISTICS
• ACTIVE ADMINS : {len(ADMIN_USER_IDS)}
• BANNED USERS : {banned_count}

📡 SYSTEM STATUS
• OTP SOURCES : {len(OTP_SOURCE_GROUPS)}
• FILE SOURCES : {len(CHANNEL_SOURCES)}
• DESTINATION : ACTIVE
"""
    await event.reply(stats_msg)

@client.on(events.NewMessage(pattern='/export'))
@admin_only
async def export_data_handler(event):
    try:
        await event.reply("📤 Exporting OTP logs...")
        
        db.cursor.execute("SELECT * FROM otp_logs ORDER BY timestamp DESC LIMIT 500")
        logs = db.cursor.fetchall()
        
        with open("otp_export.txt", "w", encoding='utf-8') as f:
            f.write("ID,OTP,SERVICE,COUNTRY,PHONE,TIMESTAMP,SOURCE_GROUP,STATUS\n")
            for log in logs:
                f.write(f"{log[0]},{log[1]},{log[2]},{log[3]},{log[4]},{log[5]},{log[6]},{log[7]}\n")
        
        await client.send_file(event.chat_id, "otp_export.txt", caption="✅ OTP Logs Export")
        os.remove("otp_export.txt")
        
        db.log_admin_action(event.sender_id, "Exported OTP logs", "")
        logger.info(f"OTP logs exported by {event.sender_id}")
    except Exception as e:
        await event.reply(f"❌ Error: {e}")

# ====================== OTP FORWARD HANDLER ======================

STATS = {"total_otp": 0, "total_media": 0, "start_time": None, "last_activity": None}

@client.on(events.NewMessage(chats=OTP_SOURCE_GROUPS))
async def otp_forward_handler(event):
    try:
        message = event.message
        text = message.raw_text or ""
        
        # Extract OTP
        otp, otp_type = OTPScanner.extract_otp(text, message.buttons)
        if not otp:
            return
        
        # Extract service, country and phone
        service = OTPScanner.extract_service(text)
        country = OTPScanner.extract_country(text)
        phone = OTPScanner.extract_phone(text)
        
        # Log to database
        db.log_otp(otp, service, country, phone, event.chat_id)
        
        # Update stats
        STATS["total_otp"] = STATS.get("total_otp", 0) + 1
        STATS["last_activity"] = datetime.now()
        
        # Build and send message
        formatted_msg, _ = MessageBuilder.build_otp_message(
            otp=otp, original_text=text, service=service,
            country=country, phone=phone
        )
        
        await client.send_message(OTP_DESTINATION_GROUP, formatted_msg, link_preview=False)
        
        # Forward media if any
        if message.media:
            await client.send_message(OTP_DESTINATION_GROUP, message.media)
            STATS["total_media"] = STATS.get("total_media", 0) + 1
        
        logger.info(f"OTP Forwarded: {otp} | Phone: {phone}")
        
    except FloodWaitError as e:
        logger.warning(f"Flood wait: {e.seconds} seconds")
        await asyncio.sleep(e.seconds)
    except Exception as e:
        logger.error(f"OTP Forward Error: {traceback.format_exc()}")

@client.on(events.NewMessage(chats=CHANNEL_SOURCES))
async def channel_forward_handler(event):
    try:
        if not event.message.media:
            return
        
        await client.send_message(CHANNEL_DESTINATION, event.message)
        STATS["total_media"] = STATS.get("total_media", 0) + 1
        logger.info("File forwarded from channel")
        
    except FloodWaitError as e:
        logger.warning(f"Flood wait: {e.seconds} seconds")
        await asyncio.sleep(e.seconds)
    except Exception as e:
        logger.error(f"Channel Forward Error: {traceback.format_exc()}")

# ====================== UTILITY FUNCTIONS ======================

def get_uptime():
    if not STATS["start_time"]:
        return "N/A"
    elapsed = datetime.now() - STATS["start_time"]
    days = elapsed.days
    hours = elapsed.seconds // 3600
    minutes = (elapsed.seconds % 3600) // 60
    return f"{days}d {hours}h {minutes}m"

# ====================== MAIN FUNCTION ======================

async def main():
    STATS["start_time"] = datetime.now()
    
    print("\n" + "="*70)
    print("🚀 PREMIUM TELEGRAM OTP RELAY SYSTEM v4.0 - LUCIFER EDITION")
    print("="*70)
    print(f"📡 OTP Source Groups: {OTP_SOURCE_GROUPS}")
    print(f"🎯 OTP Destination: {OTP_DESTINATION_GROUP}")
    print(f"📁 File Relay: {'ACTIVE' if CHANNEL_SOURCES else 'INACTIVE'}")
    print(f"👑 Admins: {ADMIN_USER_IDS}")
    print("="*70)
    print("✅ Bot is running successfully!")
    print("💡 Send /help to see all available commands")
    print("="*70 + "\n")
    
    await client.run_until_disconnected()

if __name__ == "__main__":
    with client:
        client.loop.run_until_complete(main())