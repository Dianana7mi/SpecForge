from contract_app import currency


def test_currency_matches_contract():
    assert currency == "CNY"
