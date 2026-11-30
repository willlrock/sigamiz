DISTRICTS = ["Mirzo-Ulug'bek", "Yunusobod", "Mirobod", "Chilonzor", "Yakkasaroy", "Shayxontohur", "Uchtepa", "Sergeli", "Yashnobod", "Bektemir", "Olmazor"]
DISTRICT_CENTERS = dict(zip(DISTRICTS, [(41.325,69.334),(41.365,69.285),(41.296,69.290),(41.285,69.203),(41.285,69.255),(41.326,69.242),(41.303,69.166),(41.226,69.220),(41.296,69.370),(41.207,69.334),(41.345,69.205)]))
UNIVERSITIES = ["TATU", "WIUT", "INHA", "O'zMU", "TMI", "TDIU", "TSUULL", "TTA", "Other"]
HOUSING_TYPES = ["Kvartira", "Xonadonli uy", "Yotoqxona", "Boshqa"]
# Monthly price per person in so'm: one range for the site, the API, the bot and search
# (frontend/map.html mirrors PRICE_MAX).
PRICE_MIN = 1
PRICE_MAX = 100_000_000
STATUS_LABELS ={'active':'Faol','hidden_pending_review':'Tekshiruvda','archived_pending_review':'Tekshiruvda (arxiv)','expired':'Muddati tugagan','removed':'O‘chirilgan'}
AMENITIES = [("wifi","Wi-Fi","has_wifi"),("ac","Konditsioner","has_ac"),("washer","Kir yuvish mashinasi","has_washing_machine"),("no_landlord","Xo'jayin hovlida turmaydi","no_landlord_in_yard"),("metro","Metro yaqin","near_metro")]

DISTRICT_ALIASES = {'mirzo ulugbek': "Mirzo-Ulug'bek", 'mirzo-ulugbek': "Mirzo-Ulug'bek", "mirzo ulug'bek": "Mirzo-Ulug'bek", 'yunusobod': 'Yunusobod', 'yunusabad': 'Yunusobod', 'mirobod': 'Mirobod', 'mirabad': 'Mirobod', 'chilonzor': 'Chilonzor', 'chilanzar': 'Chilonzor', 'yakkasaroy': 'Yakkasaroy', 'yakkasaray': 'Yakkasaroy', 'shayxontohur': 'Shayxontohur', 'shayhantaur': 'Shayxontohur', 'uchtepa': 'Uchtepa', 'sergeli': 'Sergeli', 'yashnobod': 'Yashnobod', 'yashnabad': 'Yashnobod', 'bektemir': 'Bektemir', 'olmazor': 'Olmazor', 'almazar': 'Olmazor'}
