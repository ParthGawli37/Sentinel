package sample;

/** Roles the suite signs in as: MANAGER_LOGIN / MANAGER_PASSWORD and so on. */
enum Role {
    ADMIN("admin", "Super Admin"),
    MANAGER("manager", "Shop Manager");

    final String prefix;
    final String title;

    Role(String prefix, String title) {
        this.prefix = prefix;
        this.title = title;
    }

    String password() {
        return System.getenv(prefix.toUpperCase() + "_PASSWORD");
    }
}
