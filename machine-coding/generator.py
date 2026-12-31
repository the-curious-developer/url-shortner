from abc import ABC, abstractmethod
import string, threading

class ShortCodeGenerator(ABC):
    @abstractmethod
    def generate_unique_code(self) -> str:
        pass

class ShortCodeGeneratorBase62(ShortCodeGenerator):
    # 012..9abc..xyzABC...XYZ
    ALPHABET = string.digits + string.ascii_letters

    def __init__(self):
        self.counter = 62 ** 6
        self.lock = threading.Lock()

    def _generate_base_62_string(self, num: int)->str:
        result = ""
        while num > 0:
            remainder = num % 62
            result = self.ALPHABET[remainder] + result 
            num = num // 62
        
        return result

    def generate_unique_code(self) -> str:
        # implementation based on base62 number of short code generation from 0-9, a-z, A-Z
        with self.lock:
            code = self._generate_base_62_string(self.counter)
            self.counter += 1
        
        return code