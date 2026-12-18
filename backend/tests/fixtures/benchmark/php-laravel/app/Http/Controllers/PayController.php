<?php

namespace App\Http\Controllers;

use GuzzleHttp\Client;
use Illuminate\Support\Facades\Http;
use Stripe\Charge;

class PayController
{
    public function invoice()
    {
        // Direct HTTP via Guzzle.
        $client = new Client();
        return $client->get('https://api.biz.example/invoices/42');
    }

    public function refund()
    {
        // Direct HTTP via the Laravel HTTP facade.
        return Http::post('https://api.biz.example/refunds', ['reason' => 'duplicate']);
    }

    public function chargeCard()
    {
        // Official Stripe SDK static API, actually invoked.
        return \Stripe\Charge::create([
            'amount' => 100,
            'currency' => 'usd',
        ]);
    }
}
