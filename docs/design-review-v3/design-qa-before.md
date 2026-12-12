# Design QA

Measured at 375, 390, 430 and 1440 px, scrolling top to bottom with the production float stack (chat button + WhatsApp float).

| site | viewport | overflow | float overlap | WA first view | 3-line names | prices | contrast | images | empty | tap <24 | tap <44 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| agp | m375 | 0px | 28 | 5 | 6 | 35/35 ok | 0 of 203 | 0 of 0 | 0 | 8 | 47 |
| agp | m390 | 0px | 30 | 5 | 6 | 35/35 ok | 0 of 203 | 0 of 0 | 0 | 8 | 47 |
| agp | m430 | 0px | 19 | 5 | 2 | 35/35 ok | 0 of 203 | 0 of 0 | 0 | 8 | 48 |
| agp | d1440 | 0px | 0 | 4 | 0 | 35/35 ok | 0 of 202 | 0 of 0 | 0 | 8 | 52 |
| kedai_telefon | m375 | 0px | 12 | 5 | 0 | 12/12 ok | 0 of 107 | 0 of 0 | 0 | 9 | 23 |
| kedai_telefon | m390 | 0px | 9 | 5 | 0 | 12/12 ok | 0 of 107 | 0 of 0 | 0 | 9 | 23 |
| kedai_telefon | m430 | 0px | 7 | 5 | 0 | 12/12 ok | 0 of 107 | 0 of 0 | 0 | 9 | 23 |
| kedai_telefon | d1440 | 0px | 0 | 4 | 0 | 12/12 ok | 0 of 105 | 0 of 0 | 0 | 9 | 27 |
| kek | m375 | 0px | 16 | 5 | 0 | 12/12 ok | 0 of 105 | 0 of 0 | 0 | 8 | 23 |
| kek | m390 | 0px | 14 | 5 | 0 | 12/12 ok | 0 of 105 | 0 of 0 | 0 | 8 | 23 |
| kek | m430 | 0px | 15 | 5 | 0 | 12/12 ok | 0 of 105 | 0 of 0 | 0 | 8 | 23 |
| kek | d1440 | 0px | 0 | 4 | 0 | 12/12 ok | 0 of 104 | 0 of 0 | 0 | 8 | 27 |
| mamak | m375 | 0px | 25 | 5 | 0 | 21/21 ok | 0 of 147 | 0 of 0 | 0 | 9 | 32 |
| mamak | m390 | 0px | 23 | 5 | 0 | 21/21 ok | 0 of 147 | 0 of 0 | 0 | 9 | 32 |
| mamak | m430 | 0px | 14 | 5 | 0 | 21/21 ok | 0 of 147 | 0 of 0 | 0 | 9 | 33 |
| mamak | d1440 | 0px | 0 | 5 | 0 | 21/21 ok | 0 of 145 | 0 of 0 | 0 | 9 | 37 |
| salon | m375 | 0px | 14 | 5 | 0 | 12/12 ok | 0 of 99 | 0 of 0 | 0 | 8 | 22 |
| salon | m390 | 0px | 14 | 5 | 0 | 12/12 ok | 0 of 99 | 0 of 0 | 0 | 8 | 22 |
| salon | m430 | 0px | 8 | 5 | 0 | 12/12 ok | 0 of 99 | 0 of 0 | 0 | 8 | 22 |
| salon | d1440 | 0px | 0 | 4 | 0 | 12/12 ok | 0 of 98 | 0 of 0 | 0 | 8 | 26 |

**0/5 sites pass every hard check.**

### agp
- m375 float_overlap: 28 ({"float": "whatsapp-button", "on": "RM12.50", "y": 0})
- m375 name_wrap: 6 ({"text": "Set Panglima Signature – Ayam Gepuk Telur Mata", "lines": 3})
- m375 tap_targets: 8 ({"text": "012-697 3105", "size": [109, 19]})
- m375 wa_buttons_first_view: 5
- m390 float_overlap: 30 ({"float": "whatsapp-button", "on": "RM12.50", "y": 0})
- m390 name_wrap: 6 ({"text": "Set Panglima Signature – Ayam Gepuk Telur Mata", "lines": 3})
- m390 tap_targets: 8 ({"text": "012-697 3105", "size": [109, 19]})
- m390 wa_buttons_first_view: 5
- m430 float_overlap: 19 ({"float": "binaapp-chat-btn", "on": "Pesan", "y": 838})
- m430 name_wrap: 2 ({"text": "SET PANGLIMA KRISPY – AYAM KRISPY", "lines": 3})
- m430 tap_targets: 8 ({"text": "012-697 3105", "size": [109, 19]})
- m430 wa_buttons_first_view: 5
- d1440 tap_targets: 8 ({"text": "012-697 3105", "size": [109, 19]})
- d1440 wa_buttons_first_view: 4

### kedai_telefon
- m375 float_overlap: 12 ({"float": "whatsapp-button", "on": "RM180.00", "y": 0})
- m375 tap_targets: 9 ({"text": "016-654 8210", "size": [99, 20]})
- m375 wa_buttons_first_view: 5
- m390 float_overlap: 9 ({"float": "whatsapp-button", "on": "RM120.00", "y": 0})
- m390 tap_targets: 9 ({"text": "016-654 8210", "size": [99, 20]})
- m390 wa_buttons_first_view: 5
- m430 float_overlap: 7 ({"float": "whatsapp-button", "on": "Order", "y": 419})
- m430 tap_targets: 9 ({"text": "016-654 8210", "size": [99, 20]})
- m430 wa_buttons_first_view: 5
- d1440 tap_targets: 9 ({"text": "016-654 8210", "size": [99, 20]})
- d1440 wa_buttons_first_view: 4

### kek
- m375 float_overlap: 16 ({"float": "whatsapp-button", "on": "RM95.00", "y": 0})
- m375 tap_targets: 8 ({"text": "019-331 8270", "size": [101, 22]})
- m375 wa_buttons_first_view: 5
- m390 float_overlap: 14 ({"float": "whatsapp-button", "on": "RM70.00", "y": 0})
- m390 tap_targets: 8 ({"text": "019-331 8270", "size": [101, 22]})
- m390 wa_buttons_first_view: 5
- m430 float_overlap: 15 ({"float": "binaapp-chat-btn", "on": "Tempahan 2 hari awal, pickup sendiri ata", "y": 0})
- m430 tap_targets: 8 ({"text": "019-331 8270", "size": [101, 22]})
- m430 wa_buttons_first_view: 5
- d1440 tap_targets: 8 ({"text": "019-331 8270", "size": [101, 22]})
- d1440 wa_buttons_first_view: 4

### mamak
- m375 float_overlap: 25 ({"float": "whatsapp-button", "on": "RM2.80", "y": 0})
- m375 tap_targets: 9 ({"text": "017-231 8866", "size": [93, 22]})
- m375 wa_buttons_first_view: 5
- m390 float_overlap: 23 ({"float": "whatsapp-button", "on": "RM2.50", "y": 0})
- m390 tap_targets: 9 ({"text": "017-231 8866", "size": [93, 22]})
- m390 wa_buttons_first_view: 5
- m430 float_overlap: 14 ({"float": "binaapp-chat-btn", "on": "Set sarapan roti canai + teh tarik RM5.0", "y": 0})
- m430 tap_targets: 9 ({"text": "017-231 8866", "size": [93, 22]})
- m430 wa_buttons_first_view: 5
- d1440 tap_targets: 9 ({"text": "017-231 8866", "size": [93, 22]})
- d1440 wa_buttons_first_view: 5

### salon
- m375 float_overlap: 14 ({"float": "whatsapp-button", "on": "RM20.00", "y": 0})
- m375 tap_targets: 8 ({"text": "011-229 3445", "size": [93, 22]})
- m375 wa_buttons_first_view: 5
- m390 float_overlap: 14 ({"float": "whatsapp-button", "on": "RM150.00", "y": 0})
- m390 tap_targets: 8 ({"text": "011-229 3445", "size": [93, 22]})
- m390 wa_buttons_first_view: 5
- m430 float_overlap: 8 ({"float": "whatsapp-button", "on": "Pesan", "y": 419})
- m430 tap_targets: 8 ({"text": "011-229 3445", "size": [93, 22]})
- m430 wa_buttons_first_view: 5
- d1440 tap_targets: 8 ({"text": "011-229 3445", "size": [93, 22]})
- d1440 wa_buttons_first_view: 4
