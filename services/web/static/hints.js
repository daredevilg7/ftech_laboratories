"use strict";
// Plain-language help shared by the API page and the SQLite viewer.
window.LabHints = (() => {
  const tables = {
    accounts: "Учебные счета: кому принадлежат, в какой валюте и можно ли ими пользоваться.",
    operations: "Результаты операций Ledger: что проведено, а что отклонено.",
    entries: "Записи движения денег: списание с одного счёта и зачисление на другой.",
    transfers: "Запросы на переводы и их текущие статусы.",
    status_audit: "История изменений статуса каждого перевода.",
  };
  const common = {
    id: "Уникальный номер записи в этой таблице.",
    currency: "Валюта: RUB — рубли, USD — доллары, EUR — евро.",
    amount_minor: "Сумма в копейках или центах: 25000 означает 250,00 единиц валюты.",
    payload: "Исходные параметры запроса, сохранённые в формате JSON.",
    error_code: "Короткий код причины ошибки или отказа. NULL означает, что ошибки нет.",
    correlation_id: "Код запроса, по которому можно найти связанные события в разных сервисах.",
    transfer_id: "Номер перевода, к которому относится эта запись.",
  };
  const fields = {
    accounts: {
      id: "Номер счёта внутри системы.",
      external_id: "Внешний код счёта, заданный при создании. Два счёта с одним кодом создать нельзя.",
      owner_reference: "Учебный код владельца счёта, без настоящих личных данных.",
      status: "active — счёт работает; blocked — заблокирован; closed — закрыт.",
      allow_overdraft: "Можно ли тратить больше остатка: 1 — да, 0 — нет.",
    },
    operations: {
      id: "Номер операции в Ledger. К одной успешной операции относятся две проводки.",
      operation_key: "Ключ, по которому Ledger узнаёт уже обработанную операцию и не повторяет её.",
      status: "posted — проводки сохранены; rejected — операция отклонена.",
    },
    entries: {
      id: "Номер отдельной записи о списании или зачислении.",
      operation_id: "Номер операции из таблицы operations, к которой относится эта проводка.",
      account_id: "Счёт этой записи. system:opening_balance — служебный счёт для учебного начисления.",
      direction: "debit — уменьшение остатка; credit — увеличение остатка.",
    },
    transfers: {
      id: "Номер перевода. По нему можно проверить статус и найти проводки в Ledger.",
      idempotency_key: "Ключ безопасного повтора: тот же ключ с теми же параметрами не списывает деньги повторно.",
      source_account_id: "Номер счёта, с которого переводят деньги.",
      destination_account_id: "Номер счёта, на который переводят деньги.",
      status: "pending — обрабатывается; completed — выполнен; rejected — отклонён; unknown — результат пока неизвестен.",
      posting_started: "Начали ли отправлять проводку в Ledger: 1 — да, 0 — нет. Это ещё не подтверждает успех перевода.",
    },
    status_audit: {
      id: "Номер записи в истории изменения статусов.",
      from_status: "Статус до изменения. NULL означает, что перевод только что создан.",
      to_status: "Статус, который перевод получил после этого изменения.",
      created_at: "Когда изменился статус. Время указано в UTC — всемирном времени.",
    },
  };
  const methods = {
    "accounts GET /api/v1/accounts": "Показывает все учебные счета: их номера, валюты, владельцев и статусы.",
    "accounts POST /api/v1/accounts": "Создаёт учебный счёт. Деньги на него автоматически не начисляются.",
    "accounts GET /api/v1/accounts/{id}": "Показывает один счёт по его номеру. Если счёта нет, вернёт 404.",
    "accounts PATCH /api/v1/accounts/{id}": "Меняет статус счёта или учебный код владельца. blocked запрещает новые переводы, active снимает блокировку.",
    "accounts DELETE /api/v1/accounts/{id}": "Закрывает счёт навсегда. История и остаток сохраняются, новые переводы запрещены. Повторное закрытие безопасно.",
    "ledger POST /internal/v1/opening-balances": "Начисляет учебные деньги. Повтор с той же reference не зачислит сумму второй раз.",
    "ledger POST /internal/v1/transfer-postings": "Создаёт списание и зачисление в Ledger. Это внутренний метод; запись перевода в Transfers он не создаёт.",
    "ledger GET /internal/v1/transfer-postings/{id}": "Показывает результат проводки по номеру перевода: проведена она или отклонена.",
    "ledger GET /api/v1/accounts/{id}/balance": "Считает текущий остаток счёта по всем его списаниям и зачислениям.",
    "ledger GET /api/v1/accounts/{id}/entries": "Показывает все записи о списаниях и зачислениях выбранного счёта.",
    "transfers POST /api/v1/transfers": "Создаёт перевод между счетами. Для повтора оставьте тот же Idempotency-Key и те же параметры.",
    "transfers GET /api/v1/transfers/{id}": "Показывает статус перевода. Если результат неизвестен, запрашивает его у Ledger.",
    "transfers GET /api/v1/transfers/{id}/audit": "Показывает, когда и как менялся статус выбранного перевода.",
  };
  const services = {
    accounts: "Accounts хранит счета, их валюты и статусы. Баланс здесь не хранится.",
    ledger: "Ledger хранит движения денег и рассчитывает остатки счетов.",
    transfers: "Transfers принимает переводы, проверяет их и хранит статусы.",
  };
  const own = (object, key) => Object.hasOwn(object, key) ? object[key] : undefined;
  return {
    table(name) { return own(tables, name) || "Таблица из выбранного SQLite-файла."; },
    column(table, name) {
      const specific = own(fields, table);
      return (specific && own(specific, name)) || own(common, name) ||
        "Поле из загруженной базы. Его смысл зависит от программы, которая создала этот файл.";
    },
    method(service, method, path) {
      if (path === "/health") return "Проверяет, работает ли сервис и доступна ли его база данных.";
      return own(methods, `${service} ${method} ${path}`) || "Выполняет выбранный запрос к сервису.";
    },
    service(name) { return own(services, name) || ""; },
    attach(element, text) {
      element.title = text;
      element.setAttribute("aria-description", text);
    },
  };
})();
