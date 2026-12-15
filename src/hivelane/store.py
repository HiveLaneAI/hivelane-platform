"""Compatibility facade for scripts written against the original pilot."""

from hivelane.modules.catalog.service import Catalog
from hivelane.modules.catalog.service import card_dict as card_dict
from hivelane.modules.messaging.service import Messaging
from hivelane.modules.messaging.service import message_dict as message_dict
from hivelane.workflows.contact_candidate import ContactCandidate
from hivelane.workflows.provision_agent import ProvisionAgent


class Store:
    def __init__(self, database, endpoints=None):
        self.database = database
        self.catalog = Catalog(database)
        self.messaging = Messaging(database, endpoints)
        self.provision = ProvisionAgent(database)
        self.contact = ContactCandidate(database, endpoints)

    def __getattr__(self, name):
        for component in (self.catalog, self.messaging, self.provision, self.contact):
            if hasattr(component, name):
                return getattr(component, name)
        raise AttributeError(name)
