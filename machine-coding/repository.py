from abc import ABC, abstractmethod
from models import URLMapping
import threading
from exceptions import DuplicateShortCodeError, URLNotFoundError

class LinkRepository(ABC):
    @abstractmethod
    def get(self, short_code: str, is_soft_deleted_to_be_checked=True):
        pass
    
    @abstractmethod
    def create(self, url_mapping_obj: URLMapping) -> None:
        pass 
    
    @abstractmethod
    def delete(self, short_code: str, owner_id: int) -> None:
        pass


class InMemoryLinkRepository(LinkRepository):
    def __init__(self):
        self.mapping = {}
        self.lock = threading.Lock()

    
    def get(self, short_code: str, is_soft_deleted_to_be_checked=True) -> URLMapping:
        if not self.mapping.get(short_code):
            raise URLNotFoundError("URL Not found")
        elif is_soft_deleted_to_be_checked and not self.mapping[short_code].is_active():
            raise URLNotFoundError("URL Not found")
        else:
            return self.mapping[short_code]

    def create(self, url_mapping_obj: URLMapping) -> None:
        with self.lock:
            if self.mapping.get(url_mapping_obj.short_code):
                raise DuplicateShortCodeError("Duplicate Short Code")
            else:
                self.mapping[url_mapping_obj.short_code] = url_mapping_obj
    
    def delete(self, short_code: str, owner_id: int) -> None:
        if self.mapping.get(short_code):
            self.mapping[short_code].soft_delete(owner_id)
        else:
            raise URLNotFoundError("URL Not found")
    


    

    

