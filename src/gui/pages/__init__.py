"""Page mixins for the main window. Each page's widgets and handlers live in its own module."""

from src.gui.pages.dashboard import DashboardMixin
from src.gui.pages.system import SystemPageMixin
from src.gui.pages.security import SecurityPageMixin
from src.gui.pages.network import NetworkPageMixin
from src.gui.pages.processes import ProcessesPageMixin
from src.gui.pages.privacy import PrivacyPageMixin
from src.gui.pages.debloat import DebloatPageMixin
from src.gui.pages.apps import AppsPageMixin
from src.gui.pages.cleanup import CleanupPageMixin
from src.gui.pages.storage import StoragePageMixin
from src.gui.pages.hardware import HardwarePageMixin
from src.gui.pages.passwords import PasswordsPageMixin
from src.gui.pages.tweaks import TweaksPageMixin
from src.gui.pages.about import AboutPageMixin
from src.gui.pages.settings import SettingsPageMixin
from src.gui.pages.ai import AiSettingsMixin
from src.gui.pages.gaming import GamingPageMixin
from src.gui.pages.tools import AdminToolsPageMixin

PAGE_MIXINS = (DashboardMixin, SystemPageMixin, SecurityPageMixin, NetworkPageMixin, ProcessesPageMixin, PrivacyPageMixin, DebloatPageMixin, AppsPageMixin, CleanupPageMixin, StoragePageMixin, HardwarePageMixin, PasswordsPageMixin, TweaksPageMixin, AboutPageMixin, SettingsPageMixin, AiSettingsMixin, GamingPageMixin, AdminToolsPageMixin,)
