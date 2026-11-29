# Практика: напоминания о капсулах через Amazon SES

Пошаговое руководство. Второй студент может повторить практику целиком: все команды
идут по порядку, все имена ресурсов начинаются с `ind-` и имеют тег `Lab=individual`.

---

## Цель

Отправить персонализированные HTML-письма о скором открытии капсул TimeCapsule через
Amazon SES, увидеть события доставки и отбоя, проверить три сценария «что будет, если»
и удалить все ресурсы.

## Что нужно перед началом

* аккаунт AWS с правом создавать IAM-роли, EC2 и ресурсы SES;
* AWS CLI v2 и настроенный профиль (`aws sts get-caller-identity` работает);
* Session Manager plugin для `aws ssm start-session`
  (<https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html>);
* адрес электронной почты, к которому есть доступ: на него придёт письмо подтверждения
  identity;
* регион `eu-central-1` — SES там доступен;
* аккаунт в sandbox: отправлять можно только на подтверждённые адреса и на адреса
  симулятора (`*@simulator.amazonses.com`).

Все команды ниже — для bash. Переменные задаются один раз в начале.

```bash
export REGION=eu-central-1
export SENDER="replace-me@example.com"          # адрес, который подтверждаем
export ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
```

---

## Шаг 1. Подтвердить identity отправителя

SES не отправит письмо от имени адреса, который ему не принадлежит. Подтверждение
доказывает, что адрес ваш.

```bash
aws sesv2 create-email-identity --email-identity "$SENDER" --region "$REGION"
```

На `$SENDER` придёт письмо от AWS с ссылкой. Откройте её, затем проверьте статус:

```bash
aws sesv2 get-email-identity --email-identity "$SENDER" --region "$REGION" \
  --query '{verified:VerifiedForSendingStatus,type:IdentityType}'
```

Ожидается `"verified": true`.

Тег на identity (у адреса нет префикса `ind-`, поэтому тег обязателен):

```bash
aws sesv2 tag-resource \
  --resource-arn "arn:aws:ses:$REGION:$ACCOUNT:identity/$SENDER" \
  --tags Key=Lab,Value=individual
```

## Шаг 2. Configuration set: события доставки и отбоя

Configuration set — это «профиль отправки»: к нему привязываются события, метрики
и правила. Без него SES не расскажет, что письмо отскочило.

```bash
aws sesv2 create-configuration-set \
  --configuration-set-name ind-timecapsule-ses \
  --tags Key=Lab,Value=individual
```

Создаём тему SNS, куда SES будет складывать события:

```bash
export TOPIC_ARN=$(aws sns create-topic --name ind-ses-events \
  --tags Key=Lab,Value=individual --query TopicArn --output text)
```

SES публикует в тему от своего имени, поэтому в политику темы нужно добавить
разрешение для сервиса `ses.amazonaws.com`:

```bash
cat > /tmp/ind-ses-topic-policy.json <<JSON
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "AllowSESToPublish",
    "Effect": "Allow",
    "Principal": {"Service": "ses.amazonaws.com"},
    "Action": "SNS:Publish",
    "Resource": "$TOPIC_ARN",
    "Condition": {"StringEquals": {"AWS:SourceAccount": "$ACCOUNT"}}
  }]
}
JSON

aws sns set-topic-attributes --topic-arn "$TOPIC_ARN" \
  --attribute-name Policy --attribute-value file:///tmp/ind-ses-topic-policy.json
```

Подписываем на тему очередь SQS, чтобы потом прочитать JSON события:

```bash
export QUEUE_URL=$(aws sqs create-queue --queue-name ind-ses-events-q \
  --tags Lab=individual --query QueueUrl --output text)
export QUEUE_ARN=$(aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)

cat > /tmp/ind-ses-queue-policy.json <<JSON
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Service": "sns.amazonaws.com"},
    "Action": "sqs:SendMessage",
    "Resource": "$QUEUE_ARN",
    "Condition": {"ArnEquals": {"aws:SourceArn": "$TOPIC_ARN"}}
  }]
}
JSON

aws sqs set-queue-attributes --queue-url "$QUEUE_URL" --attributes \
  "Policy=$(cat /tmp/ind-ses-queue-policy.json)"

aws sns subscribe --topic-arn "$TOPIC_ARN" --protocol sqs \
  --notification-endpoint "$QUEUE_ARN" --attributes RawMessageDelivery=true
```

Привязываем события к configuration set:

```bash
aws sesv2 create-configuration-set-event-destination \
  --configuration-set-name ind-timecapsule-ses \
  --event-destination-name sns-events \
  --event-destination '{
    "Enabled": true,
    "MatchingEventTypes": ["SEND", "DELIVERY", "BOUNCE", "COMPLAINT"],
    "SnsDestination": {"TopicArn": "'"$TOPIC_ARN"'"}
  }'
```

## Шаг 3. Роль и политика с минимальными правами

Политика разрешает отправку **только** с подтверждённого адреса и чтение своей квоты.
Ключей доступа нет: скрипт работает под ролью инстанса.

В политике два ресурса: identity отправителя **и** configuration set. Это не
перестраховка: если отправить письмо с `ConfigurationSetName`, SES проверяет
право `ses:SendEmail` на оба ARN. Пока в политике был только ARN identity,
SES возвращал `AccessDeniedException`, и сообщение выглядело как нехватка прав
на отправку, хотя причина была в configuration set.

```bash
sed -e "s|<ACCOUNT_ID>|$ACCOUNT|g" -e "s|<SENDER>|$SENDER|g" \
    -e "s|<CONFIG_SET>|ind-timecapsule-ses|g" \
    iam/ind-ses-send.json > /tmp/ind-ses-send.json

export POLICY_ARN=$(aws iam create-policy --policy-name ind-ses-send \
  --policy-document file:///tmp/ind-ses-send.json \
  --tags Key=Lab,Value=individual --query Policy.Arn --output text)

aws iam create-role --role-name ind-ses-role \
  --assume-role-policy-document file://iam/ind-ses-trust.json \
  --tags Key=Lab,Value=individual

aws iam attach-role-policy --role-name ind-ses-role --policy-arn "$POLICY_ARN"

# только для входа по Session Manager, к SES отношения не имеет
aws iam attach-role-policy --role-name ind-ses-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore

aws iam create-instance-profile --instance-profile-name ind-ses-profile \
  --tags Key=Lab,Value=individual
aws iam add-role-to-instance-profile \
  --instance-profile-name ind-ses-profile --role-name ind-ses-role
```

## Шаг 4. Запустить скрипт на инстансе под ролью

```bash
export AMI=$(aws ssm get-parameter \
  --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --query Parameter.Value --output text)
export SUBNET=$(aws ec2 describe-subnets \
  --filters Name=default-for-az,Values=true \
  --query 'Subnets[0].SubnetId' --output text)

export INSTANCE=$(aws ec2 run-instances \
  --image-id "$AMI" --instance-type t3.micro \
  --iam-instance-profile Name=ind-ses-profile \
  --subnet-id "$SUBNET" --associate-public-ip-address \
  --tag-specifications \
    'ResourceType=instance,Tags=[{Key=Name,Value=ind-ses-runner},{Key=Lab,Value=individual}]' \
  --query 'Instances[0].InstanceId' --output text)

aws ec2 wait instance-running --instance-ids "$INSTANCE"
aws ssm start-session --target "$INSTANCE"
```

Дальше команды выполняются **в сессии на инстансе** (виртуальное окружение
активируется один раз и остаётся активным в этой сессии):

```bash
sudo dnf install -y git python3-pip
git clone https://github.com/burningdora/timecapsule-ses.git
cd timecapsule-ses
python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt

export SES_REGION=eu-central-1
export SES_SENDER="replace-me@example.com"
export SES_CONFIG_SET=ind-timecapsule-ses
export SES_SANDBOX_TO="replace-me@example.com"   # подтверждённый адрес
```

Проверка, что роль работает и ключей нет:

```bash
aws sts get-caller-identity
```

В ответе будет `arn:aws:sts::...:assumed-role/ind-ses-role/...`, а не пользователь.

### Сухой прогон

```bash
python3 ses_notify.py --dry-run
```

Печатает три письма, ничего не отправляя.

### Отправка

```bash
python3 ses_notify.py
```

Ожидаемый результат — по строке на капсулу и итог:

```
капсула 41   -> inbox@example.com   отправлено  01000192...
капсула 42   -> inbox@example.com   отправлено  01000192...
капсула 43   -> inbox@example.com   отправлено  01000192...

Итого: 3 из 3
```

## Шаг 5. Проверки «что будет, если»

### 5.1 Неподтверждённый получатель

```bash
python3 ses_notify.py --break unverified
```

Ожидается `AccessDeniedException (HTTP 403)` — но не потому, что «получатель
не подтверждён»: политика роли разрешает `ses:SendEmail` только на ARN своей
identity, поэтому запрос на чужой адрес отклоняется IAM ещё до проверок SES.

Если расширить `Resource` до `identity/*`, ошибка станет другой:
`MessageRejected (HTTP 400): Email address is not verified` — это уже проверка
sandbox. Полезно увидеть обе: они выглядят похоже, но приходят с разных уровней.

### 5.2 Нехватка прав

Убираем действие из политики (в консоли IAM или командой ниже), ждём до минуты:

```bash
# выполняется на своей машине, не на инстансе
aws iam get-policy-version --policy-arn "$POLICY_ARN" --version-id v1 \
  --query PolicyVersion.Document > /tmp/policy.json
# отредактируйте /tmp/policy.json: удалите "ses:SendEmail" и "ses:SendRawEmail"
aws iam create-policy-version --policy-arn "$POLICY_ARN" \
  --policy-document file:///tmp/policy.json --set-as-default
```

Затем на инстансе:

```bash
python3 ses_notify.py --break noperm
```

Ожидается `AccessDeniedException (HTTP 403) ... not authorized to perform
'ses:SendEmail' on resource '...:identity/...'`. Полезно заодно выполнить
`python3 ses_notify.py --break quota`: `GetSendQuota` в этой же политике
остаётся разрешённым и продолжает работать. Значит, права проверяются
по каждому действию отдельно, а не «всё или ничего» на роль.

Вернуть права:

```bash
aws iam create-policy-version --policy-arn "$POLICY_ARN" \
  --policy-document file:///tmp/ind-ses-send.json --set-as-default
```

### 5.3 Слишком большое письмо

```bash
python3 ses_notify.py --break toolarge
```

Скрипт собирает письмо на 12 МБ и отправляет его через **SES v1 API**. Лимит v1 —
10 МБ, причём считается размер **после base64**, поэтому 12 МБ «сырых» данных
превращаются в 16 998 425 байт. Ожидается:

```
InvalidParameterValue (HTTP 400): Message length is more than 10485760 bytes long: '16998425'
```

Важная деталь: у **SES v2 API** лимит уже 40 МБ, и там бы это письмо прошло.
Ограничение зависит от версии API, а не только от сервиса.

### 5.4 Отбой (bounce) и жалоба (complaint)

```bash
python3 ses_notify.py --break bounce
python3 ses_notify.py --break complaint
```

SES принимает письмо (у симулятора всё «доставляется»), а затем публикует событие
в тему. Читаем очередь:

```bash
aws sqs receive-message --queue-url "$QUEUE_URL" --max-number-of-messages 10 \
  --wait-time-seconds 10 --query 'Messages[].Body' --output text
```

В теле будет JSON с `"eventType": "Bounce"`, `"bounceType": "Permanent"`,
`"bounceSubType": "General"` и диагностикой `550 5.1.1 user unknown`.
Для жалобы — `"eventType": "Complaint"` и `"complaintFeedbackType": "abuse"`.

### 5.5 Квота песочницы

```bash
python3 ses_notify.py --break quota
```

Ожидается 200 писем за 24 часа и 1 письмо в секунду — это лимиты sandbox,
а не «настройка по умолчанию для всех».

---

## Проверка результата

Практика выполнена, если:

1. `aws sesv2 get-email-identity` показывает `"verified": true`.
2. `python3 ses_notify.py` печатает `Итого: 3 из 3`, а в ящике лежат три письма
   с разными заголовками капсул.
3. `--break unverified` возвращает `AccessDeniedException`, а `--break toolarge` —
   `InvalidParameterValue` с числом `10485760`; письма при этом не отправляются.
4. `--break noperm` возвращает `AccessDenied`, `--break quota` в том же состоянии
   продолжает показывать квоту, а после возврата политики отправка снова работает.
5. `--break bounce` даёт событие `Bounce` в очереди `ind-ses-events-q`,
   `--break complaint` — событие `Complaint`.
6. `--break quota` показывает 200 писем в сутки и 1 письмо в секунду.

---

## Удаление ресурсов

Порядок важен: сначала то, что зависит от темы и роли.

```bash
# 1. инстанс
aws ec2 terminate-instances --instance-ids "$INSTANCE"
aws ec2 wait instance-terminated --instance-ids "$INSTANCE"

# 2. IAM
aws iam remove-role-from-instance-profile \
  --instance-profile-name ind-ses-profile --role-name ind-ses-role
aws iam delete-instance-profile --instance-profile-name ind-ses-profile
aws iam detach-role-policy --role-name ind-ses-role \
  --policy-arn arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore
aws iam detach-role-policy --role-name ind-ses-role --policy-arn "$POLICY_ARN"
aws iam delete-role --role-name ind-ses-role
aws iam delete-policy --policy-arn "$POLICY_ARN"

# 3. события
aws sesv2 delete-configuration-set --configuration-set-name ind-timecapsule-ses
aws sns unsubscribe --subscription-arn "$(aws sns list-subscriptions-by-topic \
  --topic-arn "$TOPIC_ARN" --query 'Subscriptions[0].SubscriptionArn' --output text)"
aws sns delete-topic --topic-arn "$TOPIC_ARN"
aws sqs delete-queue --queue-url "$QUEUE_URL"

# 4. identity
aws sesv2 delete-email-identity --email-identity "$SENDER"
```

Проверка, что ничего не осталось:

```bash
aws sesv2 list-email-identities --query 'EmailIdentities[].IdentityName'
aws sesv2 list-configuration-sets --query 'ConfigurationSets[].ConfigurationSetName'
aws sns list-topics --query 'Topics[].TopicArn'
```

Через день проверьте Billing and Cost Management: расходы появляются с задержкой.

---

## Если что-то пошло не так

| Симптом | Причина | Что делать |
|---|---|---|
| `AccessDenied` при отправке | политика не привязана к роли, в ней нет действия или нет ARN configuration set | проверить `aws iam list-attached-role-policies`, версию политики и оба значения в `Resource` |
| `MessageRejected: not verified` | получатель не подтверждён, аккаунт в sandbox | подтвердить адрес или отправить на `success@simulator.amazonses.com` |
| События не приходят в SQS | в политике темы нет `ses.amazonaws.com` | переписать политику темы (шаг 2) |
| `InvalidParameterValue` про длину | письмо больше 10 МБ после base64 | уменьшить вложение или отправлять через v2 API (40 МБ) |
| `ssm start-session` не подключается | на роли нет `AmazonSSMManagedInstanceCore` или нет плагина | привязать политику, установить плагин |
| Ресурс не удаляется | сначала нужно удалить зависимость | порядок из раздела «Удаление ресурсов» |
