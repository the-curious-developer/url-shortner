from repository import LinkRepository
from generator import ShortCodeGenerator
from urllib.parse import urlparse
from datetime import datetime
from models import URLMapping
from exceptions import InvalidAliasError, InvalidURLError, URLNotFoundError, InvalidExpiryError
from typing import Optional

RESERVE_WORDS = ["health", "admin", "api"]

class URLMappingService:
    def __init__(self, link_repository_obj: LinkRepository, short_code_generator_obj: ShortCodeGenerator):
        self.link_repository_obj = link_repository_obj
        self.short_code_generator_obj = short_code_generator_obj


    # record click count as well
    def get(self, short_code: str) -> str:
        url_map_obj = self.link_repository_obj.get(short_code)
        with url_map_obj.lock:
            url_map_obj.record_click()

        return url_map_obj.long_url


    def _is_url_valid(self, url: str) -> bool:
        if len(url) >= 2048 or (not url.startswith("https://")):
            return False

        return True


    # here i am assuming that owner_id is passed to this fn after the authentication and validation of user
    def create(self, long_url: str, owner_id: int, expiry_date: Optional[datetime]=None, custom_alias=None):
        if not self._is_url_valid(long_url):
            raise InvalidURLError("Invalid URL")
                    
        if expiry_date and expiry_date < datetime.now():
            raise InvalidExpiryError("Invalid Expiry Time")
        
        if custom_alias and custom_alias in RESERVE_WORDS:
            raise InvalidAliasError("Invalid Custom Alias Format")
        
        short_code = None

        if custom_alias:
            short_code = custom_alias
        else:
            short_code = self.short_code_generator_obj.generate_unique_code()

        url_mapping_obj = URLMapping(short_code, long_url, owner_id, expiry_date)
        self.link_repository_obj.create(url_mapping_obj)

        return short_code
        
        
    def delete(self, short_code: str, owner_id: int):
        self.link_repository_obj.delete(short_code, owner_id)


    # owner can access it
    def get_click_count_by_owner(self, short_code: str, owner_id:int) -> int:
        url_map_obj = self.link_repository_obj.get(short_code, False)

        if not url_map_obj.is_owner(owner_id):
            raise URLNotFoundError("URL Not found")

        return url_map_obj.get_click_count()

