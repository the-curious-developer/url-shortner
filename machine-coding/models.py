from datetime import datetime
import threading
from exceptions import URLNotFoundError
from typing import Optional

class URLMapping:
    def __init__(self, short_code: str, long_url: str, owner_id: int, expiry_date: Optional[datetime]=None):
        self.short_code = short_code
        self.long_url = long_url
        self.expiry_date = expiry_date
        self.is_deleted = False
        self.owner_id = owner_id
        self.click_count = 0
        self.created_at = datetime.now()
        self.lock = threading.Lock()
    

    def is_active(self) -> bool:
        return not self.is_deleted and (self.expiry_date is None or self.expiry_date > datetime.now())
    
    def is_owner(self, user_id) -> bool:
        return self.owner_id == user_id
    
    def record_click(self) -> None:
        self.click_count += 1
    
    def get_click_count(self) -> int:
        return self.click_count
    
    def soft_delete(self, user_id) -> None:
        if self.owner_id == user_id:
            self.is_deleted = True
        else:
            raise URLNotFoundError("URL Not found")

