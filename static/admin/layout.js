(function () {
  const AdminSidebar = {
    props: {
      items: {
        type: Array,
        default: () => []
      },
      active: {
        type: String,
        default: ""
      }
    },
    emits: ["select"],
    template: `
      <aside class="admin-sidebar">
        <a class="admin-brand" href="/admin">
          <span class="brand-mark"><i class="bi bi-speedometer2"></i></span>
          <span>后台管理</span>
        </a>
        <nav class="admin-menu" aria-label="后台菜单">
          <template v-for="item in items" :key="item.key || item.href || item.label">
            <a
              v-if="item.href"
              class="admin-menu-item"
              :class="item.className"
              :href="item.href"
              :target="item.target || null"
              :rel="item.rel || null"
              :title="item.title || item.label"
            >
              <i class="bi" :class="item.icon"></i>
              <span>{{ item.label }}</span>
            </a>
            <button
              v-else
              class="admin-menu-item"
              :class="[{ active: active === item.key }, item.className]"
              type="button"
              :title="item.title || item.label"
              @click="$emit('select', item.key)"
            >
              <i class="bi" :class="item.icon"></i>
              <span>{{ item.label }}</span>
            </button>
          </template>
        </nav>
      </aside>
    `
  };

  const AdminHeader = {
    props: {
      eyebrow: {
        type: String,
        default: ""
      },
      title: {
        type: String,
        default: "后台管理"
      }
    },
    template: `
      <header class="admin-header">
        <div class="min-w-0">
          <div v-if="eyebrow" class="small text-body-secondary">{{ eyebrow }}</div>
          <h1 class="h5 mb-0">{{ title }}</h1>
        </div>
        <div class="admin-header-actions">
          <slot name="actions"></slot>
        </div>
      </header>
    `
  };

  const AdminUserMenu = {
    props: {
      open: {
        type: Boolean,
        default: false
      },
      userLabel: {
        type: String,
        default: "admin"
      },
      currentPassword: {
        type: String,
        default: ""
      },
      newPassword: {
        type: String,
        default: ""
      },
      loading: {
        type: Boolean,
        default: false
      },
      message: {
        type: String,
        default: ""
      },
      ok: {
        type: Boolean,
        default: false
      }
    },
    emits: [
      "toggle",
      "update-current-password",
      "update-new-password",
      "change-password",
      "logout"
    ],
    template: `
      <div class="admin-user-menu">
        <button
          class="btn btn-outline-secondary btn-sm admin-user-button"
          type="button"
          aria-haspopup="menu"
          :aria-expanded="open ? 'true' : 'false'"
          @click="$emit('toggle')"
        >
          <i class="bi bi-person-circle"></i>
          <span>{{ userLabel }}</span>
          <i class="bi bi-chevron-down small"></i>
        </button>
        <div v-if="open" class="admin-user-popover">
          <div class="small text-body-secondary mb-2">管理员账号</div>
          <form class="d-grid gap-2" @submit.prevent="$emit('change-password')">
            <input
              class="form-control form-control-sm"
              type="password"
              placeholder="当前密码"
              autocomplete="current-password"
              :value="currentPassword"
              @input="$emit('update-current-password', $event.target.value)"
            />
            <input
              class="form-control form-control-sm"
              type="password"
              placeholder="新密码"
              autocomplete="new-password"
              :value="newPassword"
              @input="$emit('update-new-password', $event.target.value)"
            />
            <button class="btn btn-outline-info btn-sm" type="submit" :disabled="loading">
              <i class="bi bi-key"></i>
              <span class="ms-1">修改密码</span>
            </button>
          </form>
          <div v-if="message" class="small mt-2" :class="ok ? 'text-success' : 'text-danger'">{{ message }}</div>
          <hr class="my-3" />
          <button class="btn btn-outline-secondary btn-sm w-100" type="button" @click="$emit('logout')">
            <i class="bi bi-box-arrow-right"></i>
            <span class="ms-1">退出登录</span>
          </button>
        </div>
      </div>
    `
  };

  const AdminShell = {
    components: {
      AdminHeader,
      AdminSidebar
    },
    props: {
      activeMenu: {
        type: String,
        default: ""
      },
      eyebrow: {
        type: String,
        default: ""
      },
      menuItems: {
        type: Array,
        default: () => []
      },
      title: {
        type: String,
        default: "后台管理"
      }
    },
    emits: ["select-menu"],
    template: `
      <div class="admin-shell">
        <admin-sidebar :items="menuItems" :active="activeMenu" @select="$emit('select-menu', $event)"></admin-sidebar>
        <div class="admin-workbench">
          <admin-header :eyebrow="eyebrow" :title="title">
            <template #actions>
              <slot name="header-actions"></slot>
            </template>
          </admin-header>
          <main class="admin-content">
            <slot></slot>
          </main>
        </div>
      </div>
    `
  };

  window.AdminLayout = {
    AdminHeader,
    AdminShell,
    AdminSidebar,
    AdminUserMenu
  };
})();
