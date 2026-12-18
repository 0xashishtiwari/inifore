<?php

use App\Http\Controllers\PayController;
use Illuminate\Support\Facades\Route;

// Framework route registrations: not outbound API calls.
Route::get('/pay', [PayController::class, 'invoice']);
Route::post('/refund', [PayController::class, 'refund']);
