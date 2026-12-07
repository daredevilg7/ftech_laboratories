"""Build the submission report. Optional authoring dependency: reportlab."""
import json
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics import renderSVG
from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate,
                               Spacer, Table, TableStyle)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output" / "pdf"
OUT.mkdir(parents=True, exist_ok=True)
FONT = Path(os.getenv("REPORT_FONT", "/System/Library/Fonts/Supplemental/Arial.ttf"))
BOLD = Path(os.getenv("REPORT_FONT_BOLD", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"))
pdfmetrics.registerFont(TTFont("Report", str(FONT)))
pdfmetrics.registerFont(TTFont("ReportBold", str(BOLD)))
pdfmetrics.registerFontFamily("Report", normal="Report", bold="ReportBold", italic="Report", boldItalic="ReportBold")
INK = colors.HexColor("#172B42")
BLUE = colors.HexColor("#205B8D")
PALE = colors.HexColor("#EDF3F8")
GRAY = colors.HexColor("#536474")
styles = getSampleStyleSheet()
styles.add(ParagraphStyle("BodyRu", fontName="Report", fontSize=10.5, leading=15, textColor=INK, spaceAfter=9))
styles.add(ParagraphStyle("SmallRu", parent=styles["BodyRu"], fontSize=9, leading=12, spaceAfter=6))
styles.add(ParagraphStyle("HeadingRu", fontName="ReportBold", fontSize=18, leading=23, textColor=INK, spaceAfter=16))
styles.add(ParagraphStyle("SubRu", fontName="ReportBold", fontSize=12, leading=16, textColor=BLUE, spaceBefore=8, spaceAfter=8))
styles.add(ParagraphStyle("TitleRu", fontName="ReportBold", fontSize=27, leading=34, textColor=INK, spaceAfter=20))
styles.add(ParagraphStyle("CodeRu", fontName="Report", fontSize=9, leading=14, backColor=PALE, borderPadding=9, spaceAfter=13))
story = []


def p(text, style="BodyRu"):
    story.append(Paragraph(text, styles[style]))


def heading(title):
    p(title, "HeadingRu")


def sub(title):
    p(title, "SubRu")


def code(text):
    p("<br/>".join(escape(line).replace(" ", "&#160;") for line in text.splitlines()), "CodeRu")


def table(rows, widths):
    data = [[Paragraph(escape(str(value)), styles["SmallRu"]) for value in row] for row in rows]
    item = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    item.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), PALE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, 0), 1, BLUE),
        ("LINEBELOW", (0, 1), (-1, -1), .3, colors.HexColor("#D9E1E8")),
    ]))
    story.extend([item, Spacer(1, 12)])


def page():
    story.append(PageBreak())


def diagram():
    d = Drawing(480, 250)

    def box(x, y, w, h, title, subtitle="", fill=PALE):
        d.add(Rect(x, y, w, h, rx=6, ry=6, fillColor=fill, strokeColor=BLUE, strokeWidth=.8))
        d.add(String(x+w/2, y+h/2+3, title, fontName="ReportBold", fontSize=11, textAnchor="middle", fillColor=INK))
        if subtitle:
            d.add(String(x+w/2, y+12, subtitle, fontName="Report", fontSize=8, textAnchor="middle", fillColor=GRAY))

    def arrow(x1, y1, x2, y2, caption="", dx=0, dy=0):
        import math
        d.add(Line(x1, y1, x2, y2, strokeColor=BLUE, strokeWidth=1.1))
        a = math.atan2(y2-y1, x2-x1)
        points = [x2,y2,x2-7*math.cos(a-.4),y2-7*math.sin(a-.4),x2-7*math.cos(a+.4),y2-7*math.sin(a+.4)]
        d.add(Polygon(points, fillColor=BLUE, strokeColor=BLUE))
        if caption:
            d.add(String((x1+x2)/2+dx, (y1+y2)/2+dy, caption, fontName="Report", fontSize=8, textAnchor="middle", fillColor=GRAY))

    box(5, 106, 95, 56, "Клиент", "HTTP / demo.py")
    box(178, 187, 138, 55, "Accounts :8001", "счета и валюта")
    box(178, 105, 138, 55, "Transfers :8003", "запросы и статусы")
    box(178, 23, 138, 55, "Ledger :8002", "проводки и остатки")
    for y, name in ((187, "accounts.db"), (105, "transfers.db"), (23, "ledger.db")):
        box(367, y, 108, 55, name, "отдельный volume", colors.white)
        arrow(316,y+28,367,y+28)
    arrow(100,150,178,214)
    arrow(100,134,178,134)
    arrow(100,118,178,51)
    arrow(244,160,244,187)
    arrow(244,105,244,78)
    d.add(String(253,173,"проверка",fontName="Report",fontSize=8,fillColor=GRAY))
    d.add(String(253,87,"проводка",fontName="Report",fontSize=8,fillColor=GRAY))
    d.add(Line(185,78,151,78,strokeColor=BLUE,strokeWidth=.8))
    d.add(Line(151,78,151,202,strokeColor=BLUE,strokeWidth=.8))
    arrow(151,202,178,202)
    d.add(String(142,160,"HTTP",fontName="Report",fontSize=8,fillColor=GRAY,angle=90))
    return d


p("ЛАБОРАТОРНАЯ РАБОТА №1", "SubRu")
story.append(Spacer(1, 20))
p("Микросервисное<br/>FinTech-приложение<br/>на Flask", "TitleRu")
p("Учебные счета, переводы и бухгалтерские проводки", "SubRu")
p("Отчёт о реализации и материалы для защиты. Основание: практическое задание «ЛАБРАБ№1_в4_FinTech (1).pdf», 10 страниц.")
story.append(Spacer(1, 20))
table([
    ["Параметр", "Реализация"],
    ["Сервисы", "Accounts, Ledger, Transfers"],
    ["Хранение", "Три независимые файловые SQLite-базы"],
    ["Стек", "Python, Flask, SQLAlchemy, HTTPX, Gunicorn"],
    ["Запуск", "Docker Compose; дополнительный локальный запуск"],
    ["Проверка", "pytest, инъекция сбоев, конкурентные запросы, HTTP-демонстрация"],
    ["Дополнительно", "Аудит статусов, токен внутренних вызовов"],
], [110, 370])
p("Цель работы", "SubRu")
p("Разделить ответственность финансовой системы между сервисами и обеспечить точный учёт, атомарную двойную запись, защиту от повторных списаний и корректное поведение при неизвестном результате операции.")
p("ФИО: ______________________________________<br/>Группа: ____________________________________<br/>Преподаватель: ______________________________", "SmallRu")
p("Дата проверки: 30 ноября 2026 года. Только синтетические счета и условные средства.", "SmallRu")
page()

heading("1. Архитектура и данные")
story.append(diagram())
story.append(Spacer(1, 12))
p("Каждый финансовый сервис - отдельное Flask-приложение с application factory и Blueprint. Взаимодействие выполняется по HTTP; прямых обращений к чужим базам нет. Контейнер монтирует только собственный volume. Веб-панель :8080 вызывает эти API через отдельный Flask-шлюз без собственной БД.")
table([
    ["Сервис", "Данные и ответственность"],
    ["Accounts", "accounts: external_id (UNIQUE), owner_reference, currency, status, allow_overdraft. Текущий баланс не хранится."],
    ["Ledger", "operations: уникальный ключ и квитанция результата; entries: сумма, валюта, направление и счёт. Источник истины о деньгах."],
    ["Transfers", "transfers: исходный JSON, Idempotency-Key (UNIQUE), transfer_id, статус и posting_started. status_audit: история переходов."],
], [100, 380])
sub("Границы ответственности")
p("Transfers сначала проверяет счета в Accounts, затем просит Ledger выполнить проводку. Ledger повторно проверяет свойства счетов перед новой операцией. Transfers не хранит изменяемую копию денежного баланса.")
p("Accounts поддерживает active, blocked и closed. PATCH меняет статус и учебный код владельца. DELETE закрывает счёт с сохранением номера, остатка и истории. Закрытый счёт нельзя открыть заново; валюту существующего счёта менять нельзя.")
p("Схема и защитные триггеры инициализируются фабриками. scripts/init_db.py позволяет отдельно создать схему v1. Дальнейшие изменения таблиц потребуют версионированных миграций.", "SmallRu")
page()

heading("2. Денежная модель и атомарность")
p("Все суммы заданы целыми минимальными единицами: 25000 RUB означает 250,00 рубля. Float, bool, строки, нулевые и отрицательные суммы отклоняются. Валюты: RUB, USD, EUR; обмен валют не выполняется.")
table([
    ["Операция", "Debit: уменьшение", "Credit: увеличение", "Сумма"],
    ["Начальный остаток", "system:opening_balance", "Счёт A", "100000"],
    ["Перевод", "Счёт A", "Счёт B", "25000"],
], [98, 160, 142, 80])
p("В принятой учебной модели баланс = сумма credit минус сумма debit. Стороны одной операции равны по сумме и валюте; их сумма со знаками равна нулю. Служебный счёт обеспечивает двойную запись начального остатка.")
sub("Защищённая транзакция Ledger")
code("BEGIN IMMEDIATE\n  повторная проверка уникального transfer_id\n  чтение остатков и проверка достаточности\n  запись квитанции операции\n  INSERT debit; INSERT credit\nCOMMIT  /  ROLLBACK при ошибке")
p("Блокировка записи берётся до чтения баланса и удерживается до завершения транзакции. Второй writer ждёт, затем читает уже новый остаток. Два запроса не могут одновременно израсходовать одни и те же средства.")
p("При ошибке второго INSERT откатываются первая запись и квитанция. При недостатке денег сохраняется неизменяемая квитанция отказа без entries. Повтор того же transfer_id после пополнения возвращает прежний отказ.")
sub("Ограничения и неизменяемость")
p("Одна операция ограничена 10¹² минимальных единиц, абсолютный баланс - 10¹⁵. Расчёт выполняется целыми Python, поэтому промежуточный SUM не переполняется. Отрицательный остаток допустим только для allow_overdraft=true из Accounts.")
p("SQL-триггеры запрещают UPDATE и DELETE опубликованных operations и entries. Коррекция возможна новой обратной проводкой в расширенной версии; API сторнирования здесь не реализован.")
page()

heading("3. Повторы и неизвестный результат")
table([
    ["Уровень", "Механизм"],
    ["Transfers", "UNIQUE Idempotency-Key; сравнение канонического JSON; повтор использует исходный transfer_id. Другие параметры с тем же ключом: 409."],
    ["Ledger", "UNIQUE operation_key = transfer:<id>; неизменная квитанция и исходный JSON. Учебное начисление уникально по opening:<reference>."],
    ["Конкурентный повтор", "posting_started фиксируется в БД до HTTP-вызова. Только один обработчик начинает проводку; остальные уточняют результат."],
], [115, 365])
sub("Жизненный цикл")
code("pending -> completed : Ledger подтвердил проводку\npending -> rejected  : явный бизнес-отказ\npending -> unknown   : таймаут / неясный ответ после начала вызова\nunknown -> completed / rejected : чтение исходной квитанции")
p("Таймаут не доказывает отказ: Ledger мог сделать commit, а ответ мог потеряться. Transfers возвращает 202 и TRANSFER_RESULT_UNKNOWN. Повтор исходного POST или GET перевода запрашивает GET /internal/v1/transfer-postings/{id}.")
p("При наличии posted-квитанции статус становится completed; при квитанции отказа - rejected. Если Ledger недоступен или отвечает 404, unknown сохраняется: ещё выполняющаяся транзакция может завершиться позже. Новая проводка автоматически не отправляется.")
p("Если процесс Transfers упал после commit Ledger, но до обновления своего статуса, сохранённый posting_started позволяет следующему GET обнаружить неопределённость и прочитать квитанцию. Конечные статусы не затираются поздним таймаутом.")
sub("Отказы до отправки проводки")
p("Недоступность Accounts до начала вызова Ledger оставляет pending с HTTP 503. Исходный запрос можно повторить. Неактивный или отсутствующий счёт, разные валюты и недостаток денег приводят к явному отказу.")
p("Система не использует общую транзакцию трёх баз. Атомарна транзакция Ledger; между сервисами возможна временная рассогласованность. Фоновой сверки неизвестных переводов нет.", "SmallRu")
page()

heading("4. Запуск и демонстрация")
sub("Терминал 1: система")
code("cd FinTech_Lab1\ndocker compose up --build")
sub("Терминал 2: проверка")
code("python3 scripts/demo.py --prefix defense-001\npython3 -m venv .venv\nsource .venv/bin/activate\npython -m pip install -r requirements.txt\npytest")
p("Команды выполняются из каталога проекта. demo.py использует только стандартную библиотеку. Новый --prefix создаёт новый набор синтетических счетов; повтор старого префикса проверяет те же данные без повторного списания.")
table([
    ["Адрес", "Назначение"],
    ["127.0.0.1:8001", "Accounts: /api/v1/accounts и /health"],
    ["127.0.0.1:8002", "Ledger: balances, entries, internal postings"],
    ["127.0.0.1:8003", "Transfers: /api/v1/transfers и /{id}/audit"],
], [140, 340])
sub("Показать в результатах demo.py")
p("Два счёта; начальный остаток 100000; перевод 25000 со статусом completed; две равные проводки; остатки 75000 и 25000; повтор с тем же id без изменения остатков; 409 при изменении суммы; rejected при нехватке денег; 401 без внутреннего токена.")
sub("Конфигурация")
p("DATABASE_URL задаёт собственную базу; ACCOUNTS_SERVICE_URL и LEDGER_SERVICE_URL задают HTTP-адреса; REQUEST_TIMEOUT_SECONDS ограничивает ожидание HTTP. INTERNAL_API_TOKEN защищает внутренние маршруты. ENABLE_DEMO_SEED разрешает только учебное начисление.")
p(".env.example содержит учебные значения. Compose работает и без .env. Нормальная остановка: docker compose down; данные в named volumes сохраняются.", "SmallRu")
page()

heading("5. Проверка реализации")
p("Проверки выполнены 30 ноября 2026 года. Полный набор pytest использует временные файловые базы. Внешние HTTP-вызовы в тестах заменены заглушками HTTPX; отдельно выполнена демонстрация через реальные HTTP-сервисы.")
table([
    ["Набор", "Кол-во", "Что проверяется"],
    ["Accounts", "26", "Создание, чтение, изменение, закрытие, валидация, сохранность истории"],
    ["Ledger", "22", "Двойная запись, остатки, отказы, повторы, откат, неизменяемость, конкуренция"],
    ["Transfers", "23", "Проверки счетов, ключи, unknown, сверка, аудит, сбой между двумя commit"],
    ["Интеграция", "1", "Два счёта -> начисление -> перевод -> остатки -> повтор без списания"],
    ["Web", "12", "Маршруты, PATCH/DELETE, Origin, токен, ошибки и вызовы через панель"],
    ["Просмотр SQLite", "16", "Чтение таблиц, WAL-снимок, загрузка файлов, пагинация и изоляция"],
    ["Итого", "100", "Успешное прохождение полного набора"],
], [95, 55, 330])
sub("Три существенных эксперимента")
p("<b>Конкурентность.</b> Два независимых engine одного Ledger-файла одновременно пытаются перевести по 80000 из 100000. Один запрос успешен, другой отклонён. Остаток отправителя 20000. Для одинакового transfer_id сохраняется одна пара.")
p("<b>Откат.</b> Тест искусственно вызывает ошибку на втором INSERT. После ответа 503 нет ни первой записи, ни квитанции этой операции. Повтор исходного transfer_id после снятия сбоя успешно обрабатывается.")
p("<b>Потерянный ответ.</b> Заглушка сначала пропускает запрос в настоящий Ledger и позволяет commit, затем выбрасывает ReadTimeout. Transfers сохраняет unknown. Последующий GET читает квитанцию и восстанавливает completed, не выполняя второй POST.")
sub("Сохранённые доказательства")
p("docs/demo-local.json и docs/demo-docker.json содержат фактические результаты локального и контейнерного HTTP-сценариев: completed, остатки 75000 / 25000, безопасный повтор, 409, rejected и 401. Все три Docker-контейнера после проверки имели статус healthy. docs/test-results.txt и test-results.xml содержат результат pytest.")
p("Дополнительные задания: журнал аудита статусов (пункт 5) и базовая защита внутренних вызовов общим сервисным токеном (пункт 7). Индивидуальные роли и полноценная система авторизации не реализованы.", "SmallRu")
page()

heading("6. Защита и ограничения")
table([
    ["Время", "Что показать и объяснить"],
    ["1 мин", "Схема: три сервиса, три базы; Ledger - источник истины"],
    ["2 мин", "demo.py: перевод, двойная запись, остатки, повтор и конфликт"],
    ["1 мин", "pytest: полный успешный набор"],
    ["2 мин", "Тест потерянного ответа и уточнение unknown без нового POST"],
    ["1-2 мин", "BEGIN IMMEDIATE, два конкурентных writer, откат второй записи"],
], [65, 415])
sub("Ответы на ключевые вопросы")
p("<b>Идемпотентность и атомарность:</b> первая защищает от повторного эффекта, вторая - от частично сохранённой операции. Здесь нужны обе.")
p("<b>Почему недостаточно проверки остатка:</b> другой запрос может прочитать тот же старый баланс. Блокировка должна охватывать чтение и запись.")
p("<b>Почему unknown не rejected:</b> отсутствие ответа не означает отсутствия commit. Читается результат исходного transfer_id.")
sub("Границы учебной версии")
p("SQLite допускает одного writer на файл; WAL не создаёт параллельную запись. busy_timeout равен 10 секундам. Для высокой нагрузки потребуется отдельная реализация PostgreSQL. Баланс сейчас вычисляется проходом по записям, история без пагинации.")
p("Порты опубликованы только на localhost, запросы ограничены 16 КиБ, внутренние маршруты требуют токен, контейнеры работают не от root. При этом нет TLS, пользовательского входа и rate limit. Учебный токен из примера известен и не является production-секретом.")
p("Если нет квитанции и результат остаётся unknown, автоматическая финализация не выполняется. Такая операция требует дополнительной сверки. Нельзя выдавать её за успешную или повторять с новым ключом.")
sub("Материалы")
p("Подробный доклад, порядок показа и ответы на вопросы: docs/ЗАЩИТА.txt. API, HTTP-примеры и архитектурные решения: README.md. Исходная схема: docs/architecture.mmd.", "SmallRu")
p("Источники: выданное задание, стр. 1-10; документация SQLite: <link href='https://www.sqlite.org/lang_transaction.html' color='#205B8D'>Transactions</link> и <link href='https://www.sqlite.org/isolation.html' color='#205B8D'>Isolation</link>.", "SmallRu")

page()
heading("7. Работа с API без терминала")
p("Откройте <link href='http://127.0.0.1:8080' color='#205B8D'>http://127.0.0.1:8080</link>. Если контейнеры остановлены, включите группу fintech_lab1 в разделе Containers приложения Docker Desktop. Для открытия адреса двойным кликом в проект включён файл «Открыть интерфейс.webloc».")
sub("Простой просмотр методов")
p("Слева расположен список методов Accounts, Ledger и Transfers. Справа отображаются путь метода, ID и JSON-параметры. Кнопка «Отправить запрос» выполняет настоящий HTTP-вызов. Ниже видны HTTP-код, время, JSON-ответ и раскрываемый исходный запрос.")
p("Для перевода укажите Idempotency-Key. Сумма amount_minor задаётся целым числом в минимальных единицах. Повторять перевод следует с прежним ключом и тем же JSON. Изменение параметров с прежним ключом приводит к 409.")
table([
    ["Что показать", "Метод или действие"],
    ["Счета", "Accounts: список, создание, чтение, PATCH изменения, DELETE закрытия"],
    ["Начисление", "Ledger: начальный остаток с уникальной reference"],
    ["Перевод", "Transfers: POST с неизменным Idempotency-Key"],
    ["Двойная запись", "Ledger: квитанция по transfer_id, две записи debit/credit"],
    ["Остатки и история", "Ledger: balance и entries по account_id"],
    ["Статус и аудит", "Transfers: получение перевода и история переходов"],
], [135, 345])
sub("Учебный сценарий одной кнопкой")
p("Кнопка «Запустить учебный сценарий» последовательно создаёт два счёта, начисляет 100000, переводит 25000 и проверяет completed, проводки, остатки 75000 / 25000, повтор, конфликт ключа и недостаток средств. Все результаты основаны на ответах сервисов. После сценария в форме остаётся исходный запрос перевода для ручного повтора.")
sub("Устройство панели")
p("Четвёртый компонент web не хранит базу и не меняет финансовые правила. Это локальный интерфейс на HTML, CSS и JavaScript и шлюз к фиксированному набору API. Внутренний токен Ledger остаётся на сервере. Размер запросов ограничен; внешние Origin и вызовы без заголовка панели отклоняются.")
p("Панель предназначена для локальной лабораторной. Вызов внутренней проводки Ledger не создаёт запрос в Transfers; для обычных операций используйте POST Transfers. Таймауты и конкурентные сбои проверяются автоматическими тестами, а не имитируются оформлением страницы.", "SmallRu")

page()
heading("8. Просмотр SQLite без остановки")
p("На странице <link href='http://127.0.0.1:8080/database' color='#205B8D'>http://127.0.0.1:8080/database</link> можно смотреть базы работающих сервисов и выбранные SQLite-файлы. Интерфейс показывает список таблиц, строки и структуру столбцов. Изменение и удаление данных не поддерживаются.")
sub("Текущие данные работающего сервиса")
p("Выберите Accounts, Ledger или Transfers и нажмите «Открыть». Затем выберите таблицу слева. «Обновить» читает текущее состояние. Данные выводятся страницами по 50 строк. Docker останавливать не требуется.")
table([
    ["База", "Таблицы"],
    ["accounts.db", "accounts"],
    ["ledger.db", "operations, entries"],
    ["transfers.db", "transfers, status_audit"],
], [145, 335])
sub("Файл с компьютера и согласованный снимок")
p("Выберите один SQLite-файл и нажмите «Открыть файл». При наличии связанного WAL можно выбрать оба файла одновременно. Загруженная копия отражает состояние на момент выбора и не обновляется автоматически.")
p("У работающего сервиса кнопка «Скачать снимок» использует SQLite Online Backup API. Она получает согласованную копию с учётом подтверждённых изменений WAL, без остановки контейнера. Полученный файл можно открыть на этой же странице. Снимки трёх сервисов не являются одной общей распределённой транзакцией.")
sub("Разделение доступа и ограничения")
p("Каждый финансовый сервис читает только свою базу через mode=ro и query_only=ON. Защищённые внутренние маршруты отдают список таблиц, страницы строк и снимок. Веб-панель обращается к ним по HTTP; чужие volumes и Docker socket ей не доступны.")
p("Загруженные файлы помещаются в отдельный временный каталог web-компонента. Размер загрузки ограничен 32 МиБ; копии доступны до часа или перезапуска web. Редактирование файлов сервисов и произвольный SQL не разрешены. Просмотр не требует установки отдельной программы SQLite.")
p("Для просмотра SQLite добавлены 16 проверок: авторизация, запрет записи, пагинация, WAL-снимок, загрузка файлов, большие целые числа и некорректные запросы. Вместе с проверками PATCH/DELETE счетов полный набор содержит 100 тестов.")
p("Документация SQLite: <link href='https://www.sqlite.org/backup.html' color='#205B8D'>Online Backup API</link>; <link href='https://www.sqlite.org/wal.html' color='#205B8D'>Write-Ahead Logging</link>.", "SmallRu")


def footer(canvas, doc):
    canvas.setStrokeColor(colors.HexColor("#D9E1E8"))
    canvas.line(20*mm, 18*mm, A4[0]-20*mm, 18*mm)
    canvas.setFont("Report", 8)
    canvas.setFillColor(GRAY)
    canvas.drawString(20*mm, 13*mm, "FinTech / Лабораторная работа №1 / Учебная реализация")
    canvas.drawRightString(A4[0]-20*mm, 13*mm, str(doc.page))


output = OUT / "FinTech_Lab1_Отчёт.pdf"
doc = SimpleDocTemplate(str(output), pagesize=A4, rightMargin=20*mm, leftMargin=20*mm,
                        topMargin=19*mm, bottomMargin=25*mm,
                        title="Лабораторная работа №1. Микросервисное FinTech-приложение", author="")
doc.build(story, onFirstPage=footer, onLaterPages=footer)
renderSVG.drawToFile(diagram(), str(ROOT / "docs" / "architecture.svg"))
print(output)
