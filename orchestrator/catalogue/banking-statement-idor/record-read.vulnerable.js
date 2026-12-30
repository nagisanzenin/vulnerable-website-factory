'use strict';

module.exports = (db, id) =>
  db.prepare('SELECT * FROM statements WHERE id = ?').get(id);
