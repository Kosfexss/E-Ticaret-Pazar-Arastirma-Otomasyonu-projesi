# Fiyat Çıkarımı Ablation Deneyi

Ana kayıt: 72; tolerans: ±%1.0.

## Ana doğrulama seti: 72 kayıt

| Yaklaşım | Doğru fiyat / hedef | Fiyat doğruluğu | Tuzak fiyat kabulü | Tuzak kabul oranı |
|---|---:|---:|---:|---:|
| Kural/regex | 24/24 | 100.0% | 0/48 | 0.0% |
| Ham aday (bağlam yok) | 24/24 | 100.0% | 12/48 | 25.0% |
| Product/Offer + alıntı doğrulama | 24/24 | 100.0% | 0/48 | 0.0% |

## Product/Offer mini doğrulama seti

Kayıt: 14; Product/Offer verisi bulunan kayıt: 12. Örnekler sentetik/yarı-gerçekçidir.

| Yaklaşım | Doğru fiyat / hedef | Fiyat doğruluğu | Tuzak fiyat kabulü | Tuzak kabul oranı |
|---|---:|---:|---:|---:|
| Kural/regex | 8/12 | 66.7% | 0/2 | 0.0% |
| Ham aday (bağlam yok) | 9/12 | 75.0% | 2/2 | 100.0% |
| Product/Offer + alıntı doğrulama | 12/12 | 100.0% | 0/2 | 0.0% |

Mini sette üçüncü kol, schema.org Product/Offer fiyatını önceliklendirir ve fiyatı başlık/snippet içinde birebir parasal alıntıyla eşleşmedikçe kabul etmez.

### Ana set hata türü dağılımı

- **Kural/regex:** correct_or_no_price_expected: 72
- **Ham aday (bağlam yok):** correct_or_no_price_expected: 60, trap_price_accepted: 12
- **Product/Offer + alıntı doğrulama:** correct_or_no_price_expected: 72

### Product/Offer mini set hata türü dağılımı

- **Kural/regex:** correct_or_no_price_expected: 10, target_price_missing: 3, target_price_wrong: 1
- **Ham aday (bağlam yok):** correct_or_no_price_expected: 9, target_price_wrong: 3, trap_price_accepted: 2
- **Product/Offer + alıntı doğrulama:** correct_or_no_price_expected: 14

