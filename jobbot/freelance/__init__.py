"""Freelance section: orders from exchanges (Kwork first), checked against the freelance profile, with a draft bid.

One adapter per exchange (jobbot/freelance/adapters/) turns the exchange's page into a list of Order. Everything after that
(hard filter, LLM screening, the bid, the Telegram card, the buttons, limits, switches) is shared by all exchanges.
Nothing is ever sent to an exchange: the user reads the card and answers the customer by hand.
"""
