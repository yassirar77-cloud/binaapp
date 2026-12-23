'use client';

import { useState, useEffect } from 'react';
import { useParams, useSearchParams } from 'next/navigation';
import BinaChat from '@/components/BinaChat';

/**
 * Customer Chat Page
 *
 * Allows customers to chat about their order
 * Accessed from delivery widget tracking view
 *
 * Route: /chat/[conversationId]?customer={customerId}&name={customerName}&access={pass}
 */
export default function CustomerChatPage() {
    const params = useParams();
    const searchParams = useSearchParams();

    const conversationId = params?.conversationId as string;
    const customerId = searchParams?.get('customer');
    const customerName = searchParams?.get('name') || 'Pelanggan';
    const accessPass = searchParams?.get('access') || undefined;

    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        // Validate required parameters
        if (!conversationId) {
            setError('ID perbualan tidak sah');
            setIsLoading(false);
            return;
        }

        if (!customerId) {
            setError('ID pelanggan tidak sah');
            setIsLoading(false);
            return;
        }

        setIsLoading(false);
    }, [conversationId, customerId]);

    if (isLoading) {
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center">
                <div className="text-center">
                    <div className="animate-spin h-12 w-12 border-4 border-blue-500 border-t-transparent rounded-full mx-auto mb-4"></div>
                    <p className="text-gray-600">Memuatkan chat...</p>
                </div>
            </div>
        );
    }

    if (error) {
        return (
            <div className="min-h-screen bg-gray-50 flex items-center justify-center p-4">
                <div className="bg-white rounded-xl shadow-lg p-8 max-w-md w-full text-center">
                    <div className="text-5xl mb-4">❌</div>
                    <h1 className="text-xl font-bold mb-2">Ralat</h1>
                    <p className="text-gray-600">{error}</p>
                </div>
            </div>
        );
    }

    return (
        <div className="min-h-screen bg-[#0a0e1a] text-white">
            {/* Header */}
            <div className="bg-[#0a0e1a] border-b border-white/[0.08] sticky top-0 z-10">
                <div className="max-w-4xl mx-auto px-4 py-3">
                    <div className="flex items-center gap-3">
                        <button
                            onClick={() => window.close()}
                            className="p-2 hover:bg-white/10 rounded-lg transition-colors"
                            title="Tutup"
                        >
                            ✕
                        </button>
                        <div>
                            <h1 className="font-bold text-lg">💬 Chat BinaApp</h1>
                            <p className="text-xs text-white/60">{customerName}</p>
                        </div>
                    </div>
                </div>
            </div>

            {/* Chat Component */}
            <div className="max-w-4xl mx-auto h-[calc(100vh-72px)]">
                <BinaChat
                    conversationId={conversationId}
                    userType="customer"
                    userId={customerId!}
                    userName={customerName}
                    accessPass={accessPass}
                />
            </div>
        </div>
    );
}
