{% extends "base.html" %}
{% block content %}
<style>
  .stat-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 1.15rem;
    margin-bottom: 1.75rem;
  }

  .stat-card {
    border-radius: 16px;
    padding: 1.35rem 1.4rem;
    box-shadow: 0 10px 26px rgba(13, 43, 29, 0.08);
    border: 1px solid rgba(22, 163, 74, 0.22);
  }

  .stat-card.green {
    background: linear-gradient(155deg, rgba(220, 252, 231, 0.96) 0%, rgba(209, 250, 229, 0.92) 100%);
  }

  .stat-card.gold {
    background: linear-gradient(155deg, rgba(254, 249, 195, 0.95) 0%, rgba(254, 243, 199, 0.9) 100%);
    border-color: rgba(217, 119, 6, 0.24);
  }

  .stat-value {
    margin: 0;
    font-size: 1.85rem;
    font-weight: 800;
    letter-spacing: -0.02em;
  }

  .stat-card.green .stat-value {
    color: #064e3b;
  }

  .stat-card.gold .stat-value {
    color: #92400e;
  }

  .stat-label {
    margin: 0.4rem 0 0 0;
    font-size: 0.92rem;
    font-weight: 600;
    color: #1f2937;
  }
</style>

<section class="section" style="max-width: 1080px;">
  <!-- Top-left Profile & Saved Wallets Dropdown Menu + Log out -->
  <div style="margin-bottom: 1.25rem; display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 0.75rem;">
    <details id="profileDropdown" style="flex: 1; min-width: 240px; max-width: 680px;">
      <summary style="list-style: none; cursor: pointer; display: inline-flex; align-items: center; gap: 0.5rem; padding: 0.65rem 1.1rem; border-radius: 10px; background: linear-gradient(135deg, #0d2b1d 0%, #14532d 100%); color: #ffffff; font-weight: 700; font-size: 0.92rem; box-shadow: 0 6px 16px rgba(13, 43, 29, 0.16); user-select: none;">
        <span>☰ Profile &amp; Saved Wallets</span>
        <span style="font-size: 0.78rem; opacity: 0.9;">▼</span>
      </summary>

      <div class="panel" id="profile" style="margin-top: 0.75rem;">
        <p class="eyebrow" style="margin-bottom: 0.25rem;">Account settings</p>
        <h2 style="margin-top: 0;">Profile &amp; Saved Wallets</h2>
        <p class="muted" style="margin-bottom: 1rem;">Update your personal details and save your crypto wallet addresses for faster withdrawals.</p>

        <form method="post" action="{{ url_for('update_member_profile') }}" style="display: grid; gap: 0.9rem;">
          <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
          <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 0.85rem;">
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Full Name
              <input name="name" value="{{ user.name }}" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Phone Number
              <input name="phone" value="{{ user.phone or '' }}" placeholder="+1 555 0100" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Country
              <input name="country" value="{{ user.country or '' }}" placeholder="Your country" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
          </div>

          <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Home Address
            <input name="home_address" value="{{ user.home_address or '' }}" placeholder="Street address, city, postal code" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          </label>

          <div style="margin-top: 0.35rem; padding-top: 0.75rem; border-top: 1px solid rgba(15, 23, 42, 0.08); display: grid; gap: 0.85rem;">
            <p style="margin: 0; font-size: 0.9rem; font-weight: 700; color: #064e3b;">Saved Withdrawal Wallet Addresses</p>
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Bitcoin (BTC) Wallet
              <input name="wallet_btc" value="{{ saved_wallets['Bitcoin (BTC)'] }}" placeholder="Paste your BTC wallet address" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Ethereum (ETH) Wallet
              <input name="wallet_eth" value="{{ saved_wallets['Ethereum (ETH)'] }}" placeholder="Paste your ETH wallet address" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
            <label style="display: grid; gap: 0.3rem; font-size: 0.88rem; font-weight: 600;">Tether (USDT) Wallet
              <input name="wallet_usdt" value="{{ saved_wallets['Tether (USDT)'] }}" placeholder="Paste your USDT wallet address" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
            </label>
          </div>

          <div>
            <button class="button" type="submit">Save Profile &amp; Wallets</button>
          </div>
        </form>
      </div>
    </details>

    <form method="post" action="{{ url_for('logout') }}" class="inline">
      <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
      <button type="submit" style="cursor: pointer; padding: 0.65rem 1.1rem; border-radius: 10px; border: 1px solid rgba(153, 27, 27, 0.25); background: #ffffff; color: #991b1b; font-weight: 700; font-size: 0.92rem; box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);">
        Log out
      </button>
    </form>
  </div>

  <script>
    (function () {
      if (window.location.hash === "#profile") {
        const dd = document.getElementById("profileDropdown");
        if (dd) dd.open = true;
      }
    })();
  </script>

  <div style="margin-bottom: 1.5rem; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 1rem;">
    <div>
      <p class="eyebrow">Member portal</p>
      <h1 style="margin-bottom: 0.35rem;">Welcome, {{ user.name }}</h1>
      <p class="muted" style="margin: 0;">Track your active allocations, investment profit, withdrawals, and referrals.</p>
    </div>
    <a href="{{ url_for('plans') }}" style="display: inline-block; padding: 0.9rem 1.65rem; border-radius: 12px; background: linear-gradient(135deg, #16a34a 0%, #14532d 100%); color: #ffffff; font-weight: 900; font-size: 1.05rem; letter-spacing: 0.03em; text-transform: uppercase; text-decoration: none; box-shadow: 0 10px 24px rgba(20, 83, 45, 0.28);">
      Invest Now →
    </a>
  </div>

  <!-- Summary Stat Cards -->
  <div class="stat-grid">
    <div class="stat-card green">
      <p class="stat-value">${{ "{:,.2f}".format(total_balance) }}</p>
      <p class="stat-label">Total balance</p>
    </div>

    <div class="stat-card gold">
      <p class="stat-value">${{ "{:,.2f}".format(total_invested) }}</p>
      <p class="stat-label">Total invested amount</p>
    </div>

    <div class="stat-card green">
      <p class="stat-value">${{ "{:,.2f}".format(total_profit) }}</p>
      <p class="stat-label">Accrued profit (daily)</p>
      <p style="margin: 0.25rem 0 0 0; font-size: 0.8rem; color: #065f46; font-weight: 600;">Total at maturity: ${{ "{:,.2f}".format(total_projected_profit) }}</p>
    </div>

    <div class="stat-card gold">
      <p class="stat-value">${{ "{:,.2f}".format(total_withdrawn) }}</p>
      <p class="stat-label">Total amount withdrawn</p>
    </div>

    <div class="stat-card green">
      <p class="stat-value">{{ approved_investment_count }}</p>
      <p class="stat-label">Your investments</p>
    </div>

    <div class="stat-card gold">
      <p class="stat-value">{{ referral_count }}</p>
      <p class="stat-label">Referred members</p>
    </div>

    <div class="stat-card green">
      <p class="stat-value">{{ listing_count }}</p>
      <p class="stat-label">Published plans</p>
    </div>
  </div>

  <!-- Referral Card -->
  <div class="panel" style="margin-bottom: 1.5rem;">
    <p class="eyebrow" style="margin-bottom: 0.25rem;">Invite &amp; earn</p>
    <h2 style="margin-top: 0;">Your Referral Program</h2>
    <p class="muted" style="margin-bottom: 1rem;">Share your referral code or link with friends to grow your network.</p>

    <div style="display: grid; gap: 0.85rem;">
      <div>
        <label style="display: block; font-size: 0.82rem; font-weight: 700; color: #374151; margin-bottom: 0.3rem;">Referral Code</label>
        <div style="display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap;">
          <input id="refCodeInput" type="text" value="{{ referral_code }}" readonly style="flex: 1; min-width: 160px; padding: 0.6rem 0.75rem; border-radius: 8px; border: 1px solid #cbd5e1; background: rgba(255,255,255,0.92); font-weight: 700; color: #064e3b;">
          <button type="button" class="button secondary" onclick="copyReferral('refCodeInput', this)" style="padding: 0.58rem 0.95rem; font-size: 0.85rem;">Copy Code</button>
        </div>
      </div>

      <div>
        <label style="display: block; font-size: 0.82rem; font-weight: 700; color: #374151; margin-bottom: 0.3rem;">Referral Link</label>
        <div style="display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap;">
          <input id="refLinkInput" type="text" value="{{ referral_link }}" readonly style="flex: 1; min-width: 200px; padding: 0.6rem 0.75rem; border-radius: 8px; border: 1px solid #cbd5e1; background: rgba(255,255,255,0.92); color: #1f2937;">
          <button type="button" class="button secondary" onclick="copyReferral('refLinkInput', this)" style="padding: 0.58rem 0.95rem; font-size: 0.85rem;">Copy Link</button>
        </div>
      </div>
    </div>
  </div>

  <script>
    function copyReferral(inputId, btn) {
      const el = document.getElementById(inputId);
      if (!el) return;
      el.select();
      el.setSelectionRange(0, 99999);
      const original = btn.textContent;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(el.value).then(() => {
          btn.textContent = "Copied!";
          setTimeout(() => { btn.textContent = original; }, 1800);
        });
      } else {
        document.execCommand("copy");
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = original; }, 1800);
      }
    }
  </script>

  <!-- Investments Table -->
  <div class="panel" style="margin-bottom: 1.5rem; overflow-x: auto;">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.75rem; margin-bottom: 0.75rem;">
      <h2 style="margin: 0;">Your Investments</h2>
      <a class="button" href="{{ url_for('plans') }}" style="text-decoration: none;">New Investment</a>
    </div>
    {% if investment_rows %}
    <table style="width: 100%; border-collapse: collapse; text-align: left;">
      <thead>
        <tr>
          <th style="padding: 0.55rem;">Plan</th>
          <th style="padding: 0.55rem;">Amount</th>
          <th style="padding: 0.55rem;">Daily Accrued</th>
          <th style="padding: 0.55rem;">Total at Maturity</th>
          <th style="padding: 0.55rem;">Asset</th>
          <th style="padding: 0.55rem;">Progress</th>
          <th style="padding: 0.55rem;">Status</th>
        </tr>
      </thead>
      <tbody>
        {% for row in investment_rows %}
        <tr>
          <td style="padding: 0.55rem;">{{ row.inv.plan_title }}</td>
          <td style="padding: 0.55rem; font-weight: 700;">{{ row.inv.amount }}</td>
          <td style="padding: 0.55rem; font-weight: 700; color: #15803d;">
            ${{ "{:,.2f}".format(row.accrued_profit) }}
            <br><small style="color: #4b5563; font-weight: 500;">+${{ "{:,.2f}".format(row.daily_profit) }}/day</small>
          </td>
          <td style="padding: 0.55rem; font-weight: 700; color: #064e3b;">${{ "{:,.2f}".format(row.est_profit) }} ({{ "{:g}".format(row.profit_rate_pct) }}%)</td>
          <td style="padding: 0.55rem;">{{ row.inv.crypto }}</td>
          <td style="padding: 0.55rem;">Day {{ row.elapsed_days }}/{{ row.duration_days }}<br><small class="muted">{{ row.maturity_date }} ({{ row.remaining_days }}d left)</small></td>
          <td style="padding: 0.55rem;">{{ (row.inv.status or 'pending')|title }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    <p class="muted">You have not submitted any investment requests yet.</p>
    {% endif %}
  </div>

  <!-- Withdrawal Request Form & History -->
  <div class="panel" style="overflow-x: auto;">
    <h2>Request Withdrawal</h2>
    <form method="post" action="{{ url_for('request_withdrawal') }}" style="display: grid; gap: 0.85rem; margin-top: 0.75rem; margin-bottom: 1.5rem; max-width: 520px;">
      <input type="hidden" name="_csrf" value="{{ csrf_token() }}">
      <label>Asset
        <select id="withdrawAssetSelect" name="asset" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
          <option value="Bitcoin (BTC)">Bitcoin (BTC)</option>
          <option value="Ethereum (ETH)">Ethereum (ETH)</option>
          <option value="Tether (USDT)">Tether (USDT)</option>
        </select>
      </label>
      <label>Amount (USD)
        <input name="amount" placeholder="$500" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
      </label>
      <label>Select Saved Wallet (Optional)
        <select id="savedWalletPicker" style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1; background: rgba(255,255,255,0.92);">
          <option value="">-- Enter manually or choose a saved wallet --</option>
          {% for asset_name, addr in saved_wallets.items() %}
            {% if addr %}
              <option value="{{ addr }}" data-asset="{{ asset_name }}">{{ asset_name }}: {{ addr }}</option>
            {% endif %}
          {% endfor %}
        </select>
      </label>
      <label>Destination Wallet Address
        <input id="withdrawAddressInput" name="destination_address" placeholder="Paste your wallet address" required style="width: 100%; padding: 0.65rem; border-radius: 8px; border: 1px solid #cbd5e1;">
      </label>
      <button class="button" type="submit">Submit Withdrawal Request</button>
    </form>

    <script>
      (function () {
        const picker = document.getElementById("savedWalletPicker");
        const addrInput = document.getElementById("withdrawAddressInput");
        const assetSelect = document.getElementById("withdrawAssetSelect");
        if (picker && addrInput) {
          picker.addEventListener("change", function () {
            if (picker.value) {
              addrInput.value = picker.value;
              const selectedOpt = picker.options[picker.selectedIndex];
              const optAsset = selectedOpt ? selectedOpt.getAttribute("data-asset") : "";
              if (optAsset && assetSelect) {
                assetSelect.value = optAsset;
              }
            }
          });
        }
      })();
    </script>

    <h3>Withdrawal History</h3>
    {% if withdrawals %}
    <table style="width: 100%; border-collapse: collapse; text-align: left;">
      <thead>
        <tr>
          <th style="padding: 0.55rem;">Asset</th>
          <th style="padding: 0.55rem;">Amount</th>
          <th style="padding: 0.55rem;">Address</th>
          <th style="padding: 0.55rem;">Status</th>
        </tr>
      </thead>
      <tbody>
        {% for wd in withdrawals %}
        <tr>
          <td style="padding: 0.55rem;">{{ wd.asset }}</td>
          <td style="padding: 0.55rem; font-weight: 700;">{{ wd.amount }}</td>
          <td style="padding: 0.55rem; word-break: break-all;">{{ wd.destination_address }}</td>
          <td style="padding: 0.55rem;">{{ (wd.status or 'pending')|title }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
    {% else %}
    <p class="muted">No withdrawal requests yet.</p>
    {% endif %}
  </div>
</section>
{% endblock %}
